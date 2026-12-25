import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from modules.__syncsmith_module import SyncsmithModule

metadata = {
    "name": "systemd_script",
    "description": "Install a script with a systemd timer",
    "single_instance": False,
}


class SystemdScript(SyncsmithModule):
    def __init__(self, modulename=None):
        super().__init__(modulename)

    @staticmethod
    def _unit_value(value):
        return str(value).replace("\\", "\\\\").replace('"', '\\"')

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
                lines.append(f"{key}={SystemdScript._unit_value(item)}")
        return lines

    def apply(self, config, dry_run=False):
        script_value = config.get("script", "")
        if not script_value:
            raise ValueError("systemd_script requires a 'script' path")

        source = Path(self._render_file(script_value)).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Script not found: {script_value}")

        unit_name = source.name.rsplit(".", 1)[0] if "." in source.name else source.name
        if not re.fullmatch(r"[A-Za-z0-9_.@:-]+", unit_name):
            raise ValueError(f"Script name cannot be used as a systemd unit name: {source.name}")
        timer_options = config.get("timer", {})
        timer_lines = self._options_lines(timer_options, "timer")
        if not timer_lines:
            raise ValueError("systemd_script requires at least one timer directive (for example OnCalendar or OnBootSec)")

        system_scope = config.get("system", False)
        home = Path(os.environ.get("HOME", str(Path.home())))
        if system_scope:
            script_target = Path("/usr/local/bin") / source.name
            unit_dir = Path("/etc/systemd/system")
            sudo = [] if os.geteuid() == 0 else ["sudo"]
            systemctl = sudo + ["systemctl"]
        else:
            script_target = home / ".local/bin" / source.name
            unit_dir = home / ".config/systemd/user"
            systemctl = ["systemctl", "--user"]

        service_options = config.get("service_options", {})
        service_lines = self._options_lines(service_options, "service_options")
        service_text = "\n".join([
            "[Unit]",
            f"Description=Run {source.name}",
            "",
            "[Service]",
            f'ExecStart="{self._unit_value(script_target)}"',
            *service_lines,
            "",
            "[Install]",
            f"WantedBy={'multi-user.target' if system_scope else 'default.target'}",
            "",
        ])
        timer_text = "\n".join([
            "[Unit]",
            f"Description=Schedule {source.name}",
            "",
            "[Timer]",
            f"Unit={unit_name}.service",
            *timer_lines,
            "",
            "[Install]",
            "WantedBy=timers.target",
            "",
        ])
        unit_files = {
            f"{unit_name}.service": service_text,
            f"{unit_name}.timer": timer_text,
        }

        if dry_run:
            print(f"[DRY RUN] Would install {source} as {script_target}")
            print(f"[DRY RUN] Would install systemd units in {unit_dir} and enable {unit_name}.timer")
            return

        if system_scope:
            sudo = [] if os.geteuid() == 0 else ["sudo"]
            subprocess.run(sudo + ["install", "-D", "-m", "755", str(source), str(script_target)], check=True)
            for filename, content in unit_files.items():
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as temporary:
                    temporary.write(content)
                    temporary.flush()
                    subprocess.run(sudo + ["install", "-D", "-m", "644", temporary.name, str(unit_dir / filename)], check=True)
        else:
            script_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, script_target)
            script_target.chmod(0o755)
            unit_dir.mkdir(parents=True, exist_ok=True)
            for filename, content in unit_files.items():
                (unit_dir / filename).write_text(content, encoding="utf-8")

        subprocess.run(systemctl + ["daemon-reload"], check=True)
        subprocess.run(systemctl + ["enable", "--now", f"{unit_name}.timer"], check=True)
        print(f"Installed and enabled {unit_name}.timer ({'system' if system_scope else 'user'} units)")
