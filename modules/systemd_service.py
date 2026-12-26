import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from modules.__syncsmith_module import SyncsmithModule

metadata = {
    "name": "systemd_service",
    "description": "Install and enable a systemd service, optionally with a timer",
    "single_instance": False,
}


class SystemdService(SyncsmithModule):
    def __init__(self, modulename=None):
        super().__init__(modulename)

    @staticmethod
    def _unit_value(value):
        return str(value).replace("\\", "\\\\").replace('"', '\\"')

    @staticmethod
    def _install_user_script(source, target):
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
            temporary_path = Path(temporary.name)
        try:
            shutil.copy2(source, temporary_path)
            temporary_path.chmod(0o755)
            temporary_path.replace(target)
        finally:
            temporary_path.unlink(missing_ok=True)

    @staticmethod
    def _write_unit(path, content):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
            temporary.write(content)
            temporary_path = Path(temporary.name)
        temporary_path.replace(path)

    @staticmethod
    def _options_lines(options, label):
        if not isinstance(options, dict):
            raise ValueError(f"{label} must be a mapping of systemd directives to values")
        lines = []
        for key, value in options.items():
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", key):
                raise ValueError(f"Invalid {label} directive: {key}")
            values = value if isinstance(value, list) else [value]
            for item in values:
                if "\n" in str(item) or "\r" in str(item):
                    raise ValueError(f"Newlines are not allowed in {label} values")
                lines.append(f"{key}={SystemdService._unit_value(item)}")
        return lines

    def apply(self, config, dry_run=False):
        script_value = config.get("script", "")
        exec_start = config.get("exec_start")
        source = None
        if script_value:
            source = Path(self._render_file(script_value)).expanduser().resolve()
            if not source.is_file():
                raise FileNotFoundError(f"Script not found: {script_value}")
        elif not exec_start:
            raise ValueError("systemd_service requires either a 'script' path or 'exec_start'")
        elif not isinstance(exec_start, str):
            raise ValueError("exec_start must be a string")

        unit_name = config.get("unit_name") or (source.name.rsplit(".", 1)[0] if source and "." in source.name else source.name if source else "")
        if not re.fullmatch(r"[A-Za-z0-9_.@:-]+", unit_name):
            raise ValueError(f"Invalid systemd unit name: {unit_name}")
        timer_options = config.get("timer")
        timer_lines = self._options_lines(timer_options, "timer") if timer_options is not None else []
        if timer_options is not None and not timer_lines:
            raise ValueError("timer must contain at least one directive (for example OnCalendar or OnBootSec)")

        system_scope = config.get("system", False)
        home = Path(os.environ.get("HOME", str(Path.home())))
        if system_scope:
            script_target = Path("/usr/local/bin") / source.name if source else None
            unit_dir = Path("/etc/systemd/system")
            sudo = [] if os.geteuid() == 0 else ["sudo"]
            systemctl = sudo + ["systemctl"]
        else:
            script_target = home / ".local/bin" / source.name if source else None
            unit_dir = home / ".config/systemd/user"
            systemctl = ["systemctl", "--user"]

        unit_options = self._options_lines(config.get("unit_options", {}), "unit_options")
        service_options = config.get("service_options", {})
        service_lines = self._options_lines(service_options, "service_options")
        if source is None and "Type" not in service_options:
            service_lines.insert(0, "Type=oneshot")
        if exec_start:
            if "\n" in exec_start or "\r" in exec_start:
                raise ValueError("Newlines are not allowed in exec_start")
            start_line = f"ExecStart={exec_start}"
        else:
            start_line = f'ExecStart="{self._unit_value(script_target)}"'
        description = f"Run {source.name if source else unit_name}"
        service_text = "\n".join([
            "[Unit]",
            f"Description={description}",
            *unit_options,
            "",
            "[Service]",
            start_line,
            *service_lines,
            "",
            "[Install]",
            f"WantedBy={'multi-user.target' if system_scope else 'default.target'}",
            "",
        ])
        unit_files = {f"{unit_name}.service": service_text}
        if timer_lines:
            timer_text = "\n".join([
                "[Unit]",
                f"Description=Schedule {description[4:]}",
                "",
                "[Timer]",
                f"Unit={unit_name}.service",
                *timer_lines,
                "",
                "[Install]",
                "WantedBy=timers.target",
                "",
            ])
            unit_files[f"{unit_name}.timer"] = timer_text

        if dry_run:
            if source:
                print(f"[DRY RUN] Would install {source} as {script_target}")
            print(f"[DRY RUN] Would install systemd units in {unit_dir} and enable {unit_name}.{'timer' if timer_lines else 'service'}")
            return

        if system_scope:
            if source:
                subprocess.run(sudo + ["install", "-D", "-m", "755", str(source), str(script_target)], check=True)
            for filename, content in unit_files.items():
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as temporary:
                    temporary.write(content)
                    temporary.flush()
                    subprocess.run(sudo + ["install", "-D", "-m", "644", temporary.name, str(unit_dir / filename)], check=True)
        else:
            if source:
                self._install_user_script(source, script_target)
            unit_dir.mkdir(parents=True, exist_ok=True)
            for filename, content in unit_files.items():
                self._write_unit(unit_dir / filename, content)

        unit_to_enable = f"{unit_name}.timer" if timer_lines else f"{unit_name}.service"
        subprocess.run(systemctl + ["daemon-reload"], check=True)
        subprocess.run(systemctl + ["enable", "--now", unit_to_enable], check=True)
        print(f"Installed and enabled {unit_to_enable} ({'system' if system_scope else 'user'} units)")
