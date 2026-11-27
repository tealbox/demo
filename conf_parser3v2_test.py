"""
Cisco Configuration Parser with modern design patterns and practices.

This module provides a clean, maintainable way to parse and analyze
Cisco network device configurations.
"""
from __future__ import annotations
import re
import ipaddress
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional, Union
from pathlib import Path
from enum import Enum
from cisco_config_parser import ConfigParser
from pprint import pprint
import csv
from collections import OrderedDict
from datetime import datetime
# import tabulate

def get_index(lst, idx, default=None):
    return lst[idx] if -len(lst) <= idx < len(lst) else default

class ConfigStatus(Enum):
    """Status codes for configuration checks."""
    NOT_FOUND = "NOT_FOUND"
    NOT_SET = "NOT_SET"
    PRESENT = "PRESENT"
    DISABLED = "DISABLED"
    ENABLED = "ENABLED"

@dataclass
class ParseResult:
    """Encapsulates parsing results with metadata."""
    value: Any
    status: ConfigStatus = ConfigStatus.PRESENT

    @property
    def is_valid(self) -> bool:
        """Check if result contains valid data."""
        if self.status == ConfigStatus.NOT_FOUND:
            return False
        if isinstance(self.value, list):
            return len(self.value) > 0
        return self.value is not None

    def to_string(self, delimiter: str = "|") -> str:
        """Convert result to string representation."""
        if isinstance(self.value, list):
            return delimiter.join(map(str, self.value))
        elif isinstance(self.value, dict):
            return delimiter.join(f"{k}:{v}" for k, v in self.value.items())
        return str(self.value) if self.value is not None else str(ConfigStatus.NOT_FOUND)


class ConfigChecker(ABC):
    """Abstract base class for configuration checkers."""

    def __init__(self, parser: ConfigParser):
        self.parser = parser

    def _parse_parent(self, keyword: str) -> Union[dict, list, None]:
        """Parse parent configuration by keyword."""
        parent_regex = f".*{keyword}.*"
        data = self.parser.get_parent_child(
            parent_regex=parent_regex,
            return_json=True
        )

        if not data:
            return None
        if len(data) == 1:
            return data[0].get("parent")
        return data

    def _contains_pattern(self, pattern: str, text: str) -> list[str]:
        """Find all matches of pattern in text."""
        return re.findall(pattern, text) if text else []


class SimpleConfigChecker(ConfigChecker):
    """Checker for simple present/absent configuration items."""

    def __init__(self, parser: ConfigParser, keyword: str, negate: bool = False):
        super().__init__(parser)
        self.keyword = keyword
        self.negate = negate

    def check(self) -> ParseResult:
        data = self._parse_parent(self.keyword)
        # print(self.keyword, data)
        is_present = data is not None

        if self.negate:
            is_present = not is_present

        status = ConfigStatus.PRESENT if is_present else ConfigStatus.NOT_FOUND
        return ParseResult(value=data, status=status)


class SecurityChecker(ConfigChecker):
    """Specialized checker for security-related configurations."""

    def check_ssh_version(self) -> ParseResult:
        """Check SSH version configuration."""
        data = self._parse_parent("ssh version")
        if data is None:
            return ParseResult(ConfigStatus.NOT_FOUND, ConfigStatus.NOT_FOUND)

        version = data.split()[-1] if isinstance(data, str) else None
        return ParseResult(version)

    def check_domain_lookup(self) -> ParseResult:
        """Check if domain lookup is disabled."""
        data = self._parse_parent("domain-lookup")
        if data is None:
            return ParseResult(ConfigStatus.NOT_FOUND, ConfigStatus.NOT_FOUND)

        is_disabled = "no ip domain-lookup" in str(data)
        status = ConfigStatus.DISABLED if is_disabled else ConfigStatus.ENABLED
        return ParseResult(is_disabled, status)

    def check_http_services(self) -> ParseResult:
        """Check HTTP/HTTPS service status."""
        data = self._parse_parent("http")
        http_status = {"http": False, "https": False}

        if isinstance(data, list):
            for entry in data:
                parent = entry.get("parent", "")
                if "no ip http server" in parent:
                    http_status["http"] = True
                if "no ip http secure-server" in parent:
                    http_status["https"] = True

        return ParseResult(http_status)


class NetworkChecker(ConfigChecker):
    """Checker for network-related configurations."""

    def check_vtp_mode(self) -> ParseResult:
        """Check VTP operating mode."""
        data = self._parse_parent("vtp mode")
        if data is None:
            return ParseResult(ConfigStatus.NOT_FOUND, ConfigStatus.NOT_FOUND)

        mode = data.split()[-1] if isinstance(data, str) else None
        is_transparent = mode if not None else ConfigStatus.NOT_FOUND
        return ParseResult(is_transparent)

    def check_name_server_redundancy(self) -> ParseResult:
        """Check if redundant name servers are configured."""
        data = self._parse_parent("ip name-server")
        has_redundancy = isinstance(data, list) and len(data) >= 2
        return ParseResult(has_redundancy)

    def get_interfaces_with_load_interval(self) -> ParseResult:
        """Get interfaces with load-interval configured."""
        data = self._parse_parent("interface")
        interfaces = []
        if isinstance(data, list):
            for intf in data:
                children = intf.get("children", [])
                if any("load-interval" in child for child in children):
                    interfaces.append(intf["parent"])
                    break

        return ParseResult(interfaces)

    def check_storm_control(self) -> ParseResult:
        """Check storm control configuration."""
        data = self._parse_parent("storm")
        if data is None:
            return ParseResult(ConfigStatus.NOT_FOUND, ConfigStatus.NOT_FOUND)
        return ParseResult(data)

    def get_snmp_location(self) -> ParseResult:
        """Get SNMP location configuration."""
        data = self._parse_parent("location")
        if data is None:
            return ParseResult(ConfigStatus.NOT_FOUND, ConfigStatus.NOT_FOUND)

        location = data.split("location")[-1].strip() if isinstance(data, str) else None
        return ParseResult(location)

    def get_errdisable_recovery(self) -> ParseResult:
        """Get error disable recovery causes."""
        data = self._parse_parent("errdisable recovery")
        causes = []
        if isinstance(data, list):
            for entry in data:
                cause = entry.get("parent", "").split(" ")[-1]
                causes.append(cause)
        return ParseResult(causes if causes else None,
                         ConfigStatus.PRESENT if causes else ConfigStatus.NOT_FOUND)


class AAAChecker(ConfigChecker):
    """Checker for AAA (Authentication, Authorization, Accounting) configurations."""

    def check_authentication(self) -> ParseResult:
        """Check AAA authentication configuration."""
        return SimpleConfigChecker(self.parser, "aaa authentication").check().status

    def check_authorization(self) -> ParseResult:
        """Check AAA authorization configuration."""
        return SimpleConfigChecker(self.parser, "aaa authorization").check().status

    def check_accounting(self) -> ParseResult:
        """Check AAA accounting configuration."""
        return SimpleConfigChecker(self.parser, "aaa accounting").check().status
    ######
    def check_tacacs_groups(self) -> ParseResult:
        """Check if TACACS+ groups are configured."""
        data = self._parse_parent("aaa")
        has_tacacs = "group tacacs" in str(data).lower() if data else False
        return ParseResult(has_tacacs)

    def check_tacacs_keys(self) -> ParseResult:
        """Check TACACS server key configuration."""
        data = self._parse_parent("tacacs server")
        server_keys = []

        if isinstance(data, list):
            for server in data:
                server_name = server.get("parent", "").split(" ")[-1]
                has_key = any("key" in child for child in server.get("children", []))
                if has_key:
                    server_keys.append((server_name, True))

        return ParseResult(server_keys if server_keys else False)


class VTYChecker(ConfigChecker):
    """Checker for VTY (Virtual Terminal) configurations."""

    def check_timeouts(self) -> ParseResult:
        """Get VTY timeout configurations."""
        data = self._parse_parent("vty")
        timeouts = []

        if isinstance(data, list):
            for vty in data:
                for child in vty.get("children", []):
                    if "timeout" in child:
                        timeout_val: list = child.split("timeout")[-1].strip().split(" ")
                        tvm = int(timeout_val[0])
                        sec = int(get_index(timeout_val, 1, 0))
                        timeouts.append(f"{tvm} minutes {sec} seconds")

        return ParseResult(timeouts)

    def check_ssh_access(self) -> ParseResult:
        """Check SSH access configuration on VTY lines."""
        data = self._parse_parent("vty")
        ssh_status = []

        if isinstance(data, list):
            for vty in data:
                vty_line = vty.get("parent")
                has_ssh = "transport input ssh" in vty.get("children", [])
                ssh_status.append((vty_line, has_ssh))

        return ParseResult(ssh_status)

    def check_acl_applied(self) -> ParseResult:
        """Check if ACLs are applied to VTY lines."""
        data = self._parse_parent("vty")
        acl_pattern = re.compile(r"\b(access-list|access-class)\b", re.IGNORECASE)
        acl_status = []

        if isinstance(data, list):
            for vty in data:
                vty_line = vty.get("parent")
                has_acl = any(
                    acl_pattern.search(child)
                    for child in vty.get("children", [])
                )
                acl_status.append((vty_line, has_acl))

        return ParseResult(acl_status)

    def check_logging_sync(self) -> ParseResult:
        """Check logging synchronous on VTY lines."""
        data = self._parse_parent("vty")
        sync_lines = []

        if isinstance(data, list):
            for vty in data:
                for child in vty.get("children", []):
                    if "logging synchronous" in child:
                        sync_lines.append(vty["parent"])
                        break

        return ParseResult(sync_lines)


class BGPChecker(ConfigChecker):
    """Checker for BGP (Border Gateway Protocol) configurations."""

    def __init__(self, parser: ConfigParser):
        super().__init__(parser)
        self._bgp_config = None

    @property
    def bgp_config(self):
        """Lazy load BGP configuration."""
        if self._bgp_config is None:
            try:
                self._bgp_config = self.parser.get_bgp_config()
            except:
                return self._bgp_config
        return self._bgp_config

    def get_router_id(self) -> ParseResult:
        """Get BGP router ID."""
        if not self.bgp_config:
            return ParseResult(None, ConfigStatus.NOT_FOUND)

        router_id = self.bgp_config[0].router_id
        return ParseResult(router_id)

    def check_log_neighbor_changes(self) -> ParseResult:
        """Check if BGP neighbor change logging is enabled."""
        if not self.bgp_config:
            return ParseResult(False, ConfigStatus.NOT_FOUND)

        for line in self.bgp_config[0].children.get('Global', []):
            if "log-neighbor-changes" in line:
                return ParseResult(True, ConfigStatus.ENABLED)

        return ParseResult(False, ConfigStatus.DISABLED)

    def check_auto_summary(self) -> ParseResult:
        """Check if BGP auto-summary is configured."""
        if not self.bgp_config:
            return ParseResult(False, ConfigStatus.NOT_FOUND)

        for line in self.bgp_config[0].children.get('Global', []):
            if "auto-summary" in line:
                return ParseResult(True, ConfigStatus.ENABLED)

        return ParseResult(False, ConfigStatus.NOT_FOUND)

    def check_synchronization(self) -> ParseResult:
        """Check if BGP synchronization is configured."""
        if not self.bgp_config:
            return ParseResult(False, ConfigStatus.NOT_FOUND)

        for line in self.bgp_config[0].children.get('Global', []):
            if "synchronization" in line:
                return ParseResult(True, ConfigStatus.ENABLED)

        return ParseResult(False, ConfigStatus.DISABLED)

    def get_neighbors(self) -> ParseResult:
        """Get list of BGP neighbors."""
        neighbors = set()

        if not self.bgp_config:
            return ParseResult([], ConfigStatus.NOT_FOUND)

        for bgp in self.bgp_config:
            for line in bgp.children.get('Global', []):
                if "neighbor" in line:
                    parts = line.split()
                    if len(parts) > 1:
                        try:
                            ipaddress.ip_address(parts[1])
                            neighbors.add(parts[1])
                        except ValueError:
                            continue

        return ParseResult(list(neighbors))

    def get_neighbor_descriptions(self) -> ParseResult:
        """Get descriptions for BGP neighbors."""
        neighbors_result = self.get_neighbors()
        if not neighbors_result.is_valid:
            return ParseResult({}, ConfigStatus.NOT_FOUND)

        neighbors = neighbors_result.value
        descriptions = {}

        for bgp in self.bgp_config:
            lines = bgp.children.get('Global', [])
            for neighbor in neighbors:
                desc_line = next(
                    (line for line in lines
                     if line.startswith(f"neighbor {neighbor} description")),
                    None
                )

                if desc_line:
                    desc_text = desc_line.split(
                        f"neighbor {neighbor} description", 1
                    )[1].strip()
                    descriptions[neighbor] = desc_text or None
                else:
                    descriptions[neighbor] = None

        return ParseResult(descriptions)

    def get_aggregate_addresses(self) -> ParseResult:
        """Get BGP aggregate addresses configuration."""
        if not self.bgp_config:
            return ParseResult([], ConfigStatus.NOT_FOUND)

        aggregates = []
        for bgp in self.bgp_config:
            has_aggregate = False
            for line in bgp.children.get('Global', []):
                if "aggregate-address" in line:
                    has_aggregate = True
                    break
            aggregates.append((bgp.router_id, has_aggregate))

        return ParseResult(aggregates if aggregates else False)


class NTPChecker(ConfigChecker):
    """Checker for NTP (Network Time Protocol) configurations."""

    def get_servers(self) -> ParseResult:
        """Get configured NTP servers."""
        data = self._parse_parent("ntp")
        servers = []

        if isinstance(data, list):
            for entry in data:
                parent = entry.get("parent", "")
                ip_matches = self._contains_pattern(
                    r"\d{1,3}(?:\.\d{1,3}){3}",
                    parent
                )
                servers.extend(ip_matches)

        return ParseResult(servers)


@dataclass
class CiscoConfigAnalyzer:
    """
    Main analyzer class that coordinates all configuration checks.

    Uses composition and strategy pattern for extensibility.
    """
    config_path: Path
    parser: ConfigParser = field(init=False)

    # Checker instances
    security: SecurityChecker = field(init=False)
    network: NetworkChecker = field(init=False)
    aaa: AAAChecker = field(init=False)
    vty: VTYChecker = field(init=False)
    bgp: BGPChecker = field(init=False)
    ntp: NTPChecker = field(init=False)

    def __post_init__(self):
        """Initialize parser and checkers."""
        config_data = self.config_path.read_text()
        self.parser = ConfigParser(config_data)

        # Initialize all checkers
        self.security = SecurityChecker(self.parser)
        self.network = NetworkChecker(self.parser)
        self.aaa = AAAChecker(self.parser)
        self.vty = VTYChecker(self.parser)
        self.bgp = BGPChecker(self.parser)
        self.ntp = NTPChecker(self.parser)


    def get_hostname(self) -> str:
        """Get configured hostname."""
        data = self.parser.get_parent_child(
            parent_regex="hostname.*",
            return_json=True
        )

        if not data:
            return "NOT_SET"
        if len(data) == 1:
            return data[0].get("parent", "").split()[1]
        return "MULTIPLE_HOSTNAMES"

    def _simple_check(self, keyword: str, negate: bool = False) -> ParseResult:
        """Perform a simple configuration check."""
        checker = SimpleConfigChecker(self.parser, keyword, negate)
        return checker.check()

    # Convenience methods for common checks
    def check_tcp_keepalives_in(self) -> ParseResult:
        return self._simple_check("tcp-keepalives-in")

    def check_tcp_keepalives_out(self) -> ParseResult:
        return self._simple_check("tcp-keepalives-out")

    def check_service_timestamps_debug(self) -> ParseResult:
        return self._simple_check("service timestamps debug")

    def check_service_timestamps_log(self) -> ParseResult:
        return self._simple_check("service timestamps log")

    def check_enable_secret(self) -> ParseResult:
        return self._simple_check("enable secret")

    def check_source_route_disabled(self) -> ParseResult:
        return self._simple_check("source-route", negate=True)

    def check_spanning_tree_mode(self) -> ParseResult:
        data = self._simple_check("spanning-tree mode")
        return data.value.split(" ")[-1] if data.status == ConfigStatus.PRESENT else data.status

    def check_logging_console(self) -> ParseResult:
        return self._simple_check("logging console")

    def check_buffered(self) -> ParseResult:
        return self._simple_check("buffered")

    def check_max_age(self) -> ParseResult:
        return self._simple_check("max age")

    def check_max_fail(self) -> ParseResult:
        return self._simple_check("max-fail")

    def check_active_time(self) -> ParseResult:
        return self._simple_check("active-time")

    def check_snmpRO(self):
        RO = []
        data =  self._simple_check("snmp-server community")
        if data.status == ConfigStatus.PRESENT:
            for lines in data:
                row: list = lines['parent'].split(" ")
                if "RO" in row:
                    row.append(row.index("RO") - 1)
            return ParseResult(row)
        return ParseResult(None, ConfigStatus.NOT_FOUND)

    def check_snmpRW(self):
        RW = []
        data =  self._simple_check("snmp-server community")
        if data.status == ConfigStatus.PRESENT:
            for lines in data:
                row: list = lines['parent'].split(" ")
                if "RW" in row:
                    row.append(row.index("RW") - 1)
            return ParseResult(row)
        return ParseResult(None, ConfigStatus.NOT_FOUND)

    def check_service_password(self):
        return self._simple_check("service password")

    def check_boot_system(self):
        return self._simple_check("boot system")

    def check_username_admin(self):
        return self._simple_check("username admin")

    def check_strength(self):
        return self._simple_check("strength-check")

    def check_bootp_server(self):
        return self._simple_check("no ip bootp server")

    def check_aging_time(self):
        return self._simple_check("aging-time")

    def check_directed(self):
        return self._simple_check("directed")

    def export_all_checks(self, delimiter: str = "|") -> dict[str, str]:
        """
        Export all configuration check results comprehensively.

        Returns a dictionary with check names and their results.
        """
        results = {}

        # Helper function to process results
        def add_result(name: str, result: Any):
            if isinstance(result, ParseResult):
                if result.status == ConfigStatus.PRESENT:
                    results[name] = result.to_string(delimiter=" | ")
                else:
                    results[name] = str(result.status)
            else:
                results[name] = str(result) if result is not None or result != "" else str(ConfigStatus.NOT_FOUND)
                # results[name] = result if result is not None else ""

        # Basic System Checks
        add_result('hostname', self.get_hostname())
        add_result('tcp_keepalives_in', self.check_tcp_keepalives_in().status)
        add_result('tcp_keepalives_out', self.check_tcp_keepalives_out().status)
        add_result('service_timestamps_debug', self.check_service_timestamps_debug().status)
        add_result('service_timestamps_log', self.check_service_timestamps_log().status)
        add_result('service_password_encryption', self.check_service_password().status)
        add_result('boot_system', self.check_boot_system().status)
        add_result('enable_secret', self.check_enable_secret().status)
        add_result('username_admin', self.check_username_admin().status)
        add_result('source_route_disabled', self.check_source_route_disabled())

        # Security Checks
        add_result('ssh_version', self.security.check_ssh_version())
        add_result('domain_lookup_disabled', self.security.check_domain_lookup())
        add_result('http_services', self.security.check_http_services())
        add_result('strength_check', self.check_strength().status)
        add_result('no_ip_bootp_server', self.check_bootp_server().status)

        # AAA Checks
        add_result('aaa_authentication', self.aaa.check_authentication())
        add_result('aaa_authorization', self.aaa.check_authorization())
        add_result('aaa_accounting', self.aaa.check_accounting())
        add_result('aaa_tacacs_groups', self.aaa.check_tacacs_groups())

        # VTY Checks
        add_result('vty_timeouts', self.vty.check_timeouts())
        add_result('vty_ssh_access', self.vty.check_ssh_access())
        add_result('vty_acl_applied', self.vty.check_acl_applied())
        add_result('vty_logging_sync', self.vty.check_logging_sync())

        # Network Checks
        add_result('vtp_mode_transparent', self.network.check_vtp_mode())
        add_result('spanning_tree_mode', self.check_spanning_tree_mode())
        add_result('storm_control', self.network.check_storm_control())
        add_result('name_server_redundancy', self.network.check_name_server_redundancy())
        add_result('interfaces_load_interval', self.network.get_interfaces_with_load_interval())
        add_result('snmp_location', self.network.get_snmp_location())
        add_result('aging_time', self.check_aging_time().status)
        add_result('directed_broadcast', self.check_directed().status)

        # Logging Checks
        add_result('logging_console', self.check_logging_console().status)
        add_result('logging_buffered', self.check_buffered().status)

        # Password/Account Checks
        add_result('password_max_age', self.check_max_age().status)
        add_result('password_max_fail', self.check_max_fail().status)
        add_result('active_time', self.check_active_time().status)

        # Error Disable Recovery
        add_result('errdisable_recovery_causes', self.network.get_errdisable_recovery())

        # TACACS Checks
        add_result('tacacs_server_keys', self.aaa.check_tacacs_keys())

        # NTP Checks
        add_result('ntp_servers', self.ntp.get_servers())

        # BGP Checks
        add_result('bgp_router_id', self.bgp.get_router_id())
        add_result('bgp_log_neighbor_changes', self.bgp.check_log_neighbor_changes())
        add_result('bgp_auto_summary', self.bgp.check_auto_summary().status)
        add_result('bgp_synchronization', self.bgp.check_synchronization().status)
        add_result('bgp_neighbors', self.bgp.get_neighbors())
        add_result('bgp_neighbor_descriptions', self.bgp.get_neighbor_descriptions())
        add_result('bgp_aggregate_addresses', self.bgp.get_aggregate_addresses())
        return results

def process_directory_to_csv(
    directory_path: Union[str, Path],
    output_csv: Union[str, Path],
    file_pattern: str = "*.txt",
    delimiter: str = "|"
) -> Path:
    directory = Path(directory_path)
    output_path = Path(output_csv)

    output_path.parent.mkdir(parents=True, exist_ok=True)

    config_files = sorted(directory.glob(file_pattern))

    if not config_files:
        raise ValueError(f"No files matching '{file_pattern}' found in {directory}")

    print(f"Found {len(config_files)} configuration files to process...")

    # Collect all results
    all_results = []
    all_fieldnames = set()

    for config_file in config_files:
        print(f"Processing: {config_file.name}")

        try:
            analyzer = CiscoConfigAnalyzer(config_file)
            results = analyzer.export_all_checks(delimiter=delimiter)

            # Add filename and hostname as identifiers
            results['config_filename'] = config_file.name
            results['config_filepath'] = str(config_file)

            # Track all field names
            all_fieldnames.update(results.keys())
            all_results.append(results)

        except Exception as e:
            print(f"  Error processing {config_file.name}: {e}")
            # Add error record
            all_results.append({
                'config_filename': config_file.name,
                'config_filepath': str(config_file),
                'processing_error': str(e)
            })
            all_fieldnames.update(['config_filename', 'config_filepath', 'processing_error'])

    # Sort fieldnames for consistent column order
    fieldnames = ['config_filename', 'config_filepath', 'hostname']
    fieldnames.extend(sorted(all_fieldnames - set(fieldnames)))

    # Write to CSV
    print(f"\nWriting results to: {output_path}")
    with open(output_path, 'w', newline='', encoding='utf-8') as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(all_results)

    print(f"Successfully processed {len(all_results)} files")
    print(f"CSV file created: {output_path}")

    return output_path


def process_directory_to_csv_with_progress(
    directory_path: Union[str, Path],
    output_csv: Union[str, Path],
    file_pattern: str = "*.txt",
    delimiter: str = "|",
    show_progress: bool = True,
    error_file: Union[str, Path] = 'error.txt'
) -> tuple[Path, dict]:

    directory = Path(directory_path)
    output_path = Path(output_csv)

    # Ensure output directory exists
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Find all matching config files
    config_files = sorted(directory.glob(file_pattern))

    if not config_files:
        raise ValueError(f"No files matching '{file_pattern}' found in {directory}")

    # Statistics tracking
    stats = {
        'total_files': len(config_files),
        'successful': 0,
        'failed': 0,
        'start_time': datetime.now(),
        'errors': []
    }

    print(f"Found {len(config_files)} configuration files to process...")
    print(f"Output will be saved to: {output_path}\n")

    # Try to import tqdm for progress bar
    try:
        if show_progress:
            from tqdm import tqdm
            file_iterator = tqdm(config_files, desc="Processing configs", unit="file")
        else:
            file_iterator = config_files
    except ImportError:
        file_iterator = config_files
        if show_progress:
            print("Note: Install 'tqdm' for progress bars (pip install tqdm)\n")

    # Collect all results
    all_results = []
    all_fieldnames = set()

    for config_file in file_iterator:
        try:
            analyzer = CiscoConfigAnalyzer(config_file)
            results = analyzer.export_all_checks(delimiter=delimiter)

            # Add metadata
            results['config_filename'] = config_file.name
            results['config_filepath'] = str(config_file)
            results['processed_timestamp'] = datetime.now().isoformat()

            # Track all field names
            all_fieldnames.update(results.keys())
            all_results.append(results)
            stats['successful'] += 1

        except Exception as e:
            error_msg = f"{config_file.name}: {str(e)}"
            stats['errors'].append(error_msg)
            stats['failed'] += 1

            # Add error record
            # all_results.append({
            #     'config_filename': config_file.name,
            #     'config_filepath': str(config_file),
            #     'processing_error': str(e),
            #     'processed_timestamp': datetime.now().isoformat()
            # })
            # all_fieldnames.update([
            #     'config_filename',
            #     'config_filepath',
            #     'processing_error',
            #     'processed_timestamp'
            # ])

    # Calculate final statistics
    stats['end_time'] = datetime.now()
    stats['duration'] = (stats['end_time'] - stats['start_time']).total_seconds()
    stats['success_rate'] = stats['successful'] / stats['total_files'] if stats['total_files'] > 0 else 0

    # Sort fieldnames for consistent column order
    priority_fields = ['config_filename', 'config_filepath', 'hostname', 'processed_timestamp']
    fieldnames = [f for f in priority_fields if f in all_fieldnames]
    fieldnames.extend(sorted(all_fieldnames - set(priority_fields)))

    # Write to CSV
    print(f"\nWriting results to CSV...")
    with open(output_path, 'w', newline='', encoding='utf-8') as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(all_results)

    with open(error_file, 'w') as ef:
        ef.writelines(stats['errors'])

    # Print summary
    print("\n" + "="*60)
    print("PROCESSING COMPLETE")
    print("="*60)
    print(f"Total files:       {stats['total_files']}")
    print(f"Successful:        {stats['successful']}")
    print(f"Failed:            {stats['failed']}")
    print(f"Success rate:      {stats['success_rate']:.1%}")
    print(f"Processing time:   {stats['duration']:.2f} seconds")
    print(f"Output file:       {output_path}")
    print(f"File size:         {output_path.stat().st_size / 1024:.2f} KB")

    if stats['errors']:
        print(f"\nErrors encountered ({len(stats['errors'])}):")
        with open("errorlog.txt", 'w') as file:
            file.writelines(stats['errors'])

    print("="*60 + "\n")

    return output_path, stats


# Example usage
if __name__ == "__main__":
    process_directory_to_csv_with_progress(Path(r'running_config'), Path(r"output_temp\analysis.csv"), show_progress = False)
    # parser = CiscoConfigAnalyzer(Path(r"C:\work\wh\jan-18\running_config\running_config_MSD-ACI_SHS-AL01.txt"))
    # pprint(parser.export_all_checks())