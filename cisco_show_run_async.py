"""
Collect "show running-config" from Cisco devices concurrently with asyncio,
handling the "--More--" pager interactively instead of using "terminal length 0".

Requires:  pip install asyncssh

Usage:
    python cisco_show_run_async.py 10.0.0.1 10.0.0.2 -u admin
    python cisco_show_run_async.py -f hosts.txt -u admin --enable

Each device's config is saved as config/<IP address>.conf

"""

import argparse
import asyncio
import getpass
import re
import sys
from pathlib import Path

import asyncssh

# IOS/IOS-XE/NX-OS: " --More-- "   ASA: "<--- More --->"
MORE_AT_END_RE = re.compile(r"\s*(?:--\s*More\s*--|<-+\s*More\s*-+>)\s*$", re.IGNORECASE)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# After the pager is dismissed, the device erases the "--More--" text with
# backspaces, spaces, then backspaces again (e.g. "\b\b\b\b        \b\b\b\b").
BACKSPACE_RE = re.compile(r"\x08+ *\x08*")
# Only matches a prompt at the very end of the buffer (no re.MULTILINE), so
# "#" or ">" inside a login banner doesn't count as a prompt.
ANY_PROMPT_RE = re.compile(r"(?:^|\n)([\w.\-/:@]+(?:\([\w.\-]+\))?[>#]) ?$")
PASSWORD_RE = re.compile(r"[Pp]assword: ?$")

READ_TIMEOUT = 30  # seconds to wait for the next chunk of output


def clean(text: str) -> str:
    text = ANSI_RE.sub("", text)
    text = BACKSPACE_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "")
    return text


async def read_until(proc: asyncssh.SSHClientProcess, pattern: re.Pattern) -> str:
    """Read output until `pattern` matches the end of it, answering any
    --More-- prompts with a space along the way."""
    buf = ""
    while True:
        chunk = await asyncio.wait_for(proc.stdout.read(65535), READ_TIMEOUT)
        if not chunk:
            raise ConnectionError("Channel closed by device")
        buf += chunk

        more = MORE_AT_END_RE.search(buf)
        if more:
            buf = buf[: more.start()] + "\n"
            proc.stdin.write(" ")
            continue

        cleaned = clean(buf)
        if pattern.search(cleaned):
            return cleaned


async def send(proc: asyncssh.SSHClientProcess, command: str, pattern: re.Pattern) -> str:
    proc.stdin.write(command + "\n")
    return await read_until(proc, pattern)


def strip_echo_and_prompt(output: str, command: str, prompt_re: re.Pattern) -> str:
    lines = output.split("\n")
    if lines and command in lines[0]:
        lines = lines[1:]
    while lines and (not lines[-1].strip() or prompt_re.search(lines[-1])):
        lines.pop()
    # Collapse the blank lines left behind where --More-- prompts were removed
    text = "\n".join(lines)
    return re.sub(r"\n{2,}", "\n", text).strip("\n") + "\n"


async def get_running_config(host: str, args, password: str, secret: str | None) -> tuple[str, str]:
    """Return (device IP address, running config)."""
    async with asyncssh.connect(
        host,
        port=args.port,
        username=args.username,
        password=password,
        known_hosts=None,  # lab convenience; use a known_hosts file in production
        # kex_algs=["diffie-hellman-group1-sha1"],
        # server_host_key_algs=["ssh-rsa"],
        # encryption_algs=["aes128-cbc"],
        # macs=["hmac-sha1"],        
    ) as conn:
        ip = conn.get_extra_info("peername")[0]
        # A PTY with a normal page height (24 rows) so the device paginates
        # and we exercise the --More-- handling. Wide columns avoid line wraps.
        proc = await conn.create_process(
            term_type="vt100", term_size=(511, 24), encoding="utf-8", errors="replace"
        )

        banner = await read_until(proc, ANY_PROMPT_RE)
        prompt = ANY_PROMPT_RE.search(banner).group(1)

        if prompt.endswith(">"):
            if not secret:
                raise PermissionError(f"{host}: in user EXEC mode, use --enable")
            await send(proc, "enable", PASSWORD_RE)
            out = await send(proc, secret, ANY_PROMPT_RE)
            prompt = ANY_PROMPT_RE.search(out).group(1)
            if not prompt.endswith("#"):
                raise PermissionError(f"{host}: enable failed")

        hostname = prompt[:-1]
        exec_prompt_re = re.compile(rf"{re.escape(hostname)}#\s*$")

        command = "show running-config"
        output = await send(proc, command, exec_prompt_re)

        proc.stdin.write("exit\n")
        proc.close()
        return ip, strip_echo_and_prompt(output, command, exec_prompt_re)


async def worker(host: str, args, password: str, secret: str | None, sem: asyncio.Semaphore):
    async with sem:
        try:
            ip, config = await get_running_config(host, args, password, secret)
        except (OSError, asyncssh.Error, asyncio.TimeoutError, PermissionError) as exc:
            print(f"[FAIL] {host}: {exc!r}", file=sys.stderr)
            return host, False
        # Windows filenames can't contain ":", so IPv6 addresses use "_" instead
        path = Path(args.out) / f"{ip.replace(':', '_')}.conf"
        path.write_text(config, encoding="utf-8")
        print(f"[ OK ] {host}: {len(config.splitlines())} lines -> {path}")
        return host, True


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("hosts", nargs="*", help="Device IPs/hostnames")
    parser.add_argument("-f", "--file", help="File with one host per line")
    parser.add_argument("-u", "--username", required=True)
    parser.add_argument("-p", "--port", type=int, default=22)
    parser.add_argument("--enable", action="store_true", help="Prompt for an enable secret")
    parser.add_argument("--out", default="config", help="Output directory (files saved as <IP>.conf)")
    parser.add_argument("-c", "--concurrency", type=int, default=10)
    args = parser.parse_args()

    hosts = list(args.hosts)
    if args.file:
        hosts += [
            line.strip()
            for line in Path(args.file).read_text().splitlines()
            if line.strip() and not line.startswith("#")
        ]
    if not hosts:
        parser.error("no hosts given")

    password = getpass.getpass("SSH password: ")
    secret = getpass.getpass("Enable secret: ") if args.enable else None
    Path(args.out).mkdir(parents=True, exist_ok=True)

    sem = asyncio.Semaphore(args.concurrency)
    results = await asyncio.gather(*(worker(h, args, password, secret, sem) for h in hosts))
    failed = [h for h, ok in results if not ok]
    print(f"\nDone: {len(results) - len(failed)} succeeded, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))



# python cisco_show_run_async.py 10.0.0.1 10.0.0.2 -u admin
