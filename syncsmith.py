#!/usr/bin/env python3
import os, argparse, json, yaml, importlib, inspect
import sys
from colorama import Fore, Style
from utils.system_info import get_os_release
from utils.conditional_config import ConditionalConfig
from globals import ROOT_DIR, ENV_FILE, CONFIG_FILE, COMPILED_FILES_DIR
import subprocess
import pwd
import shutil

def load_yaml(path):
    if not path.exists(): return {}
    with open(path) as f: return yaml.safe_load(f) or {}

def _chown_compiled_files(real_user):
    command = ["chown", "-R", f"{real_user}:{real_user}", str(COMPILED_FILES_DIR)]
    if os.geteuid() != 0:
        command.insert(0, "sudo")
    subprocess.run(command, check=True)

def run_modules(config, env, args):
    dry_run = args.dry_run
    modules = config.get("modules", {})
    module_path = ROOT_DIR / "modules"
    initiated_modules = []

    REAL_USER = env.get("user", "unknown")
    REAL_USER_UID = pwd.getpwnam(REAL_USER).pw_uid
    REAL_HOME = pwd.getpwnam(REAL_USER).pw_dir
    RUNNING_AS = pwd.getpwuid(os.getuid()).pw_name
    DIR_OWNER = pwd.getpwuid(os.stat(ROOT_DIR).st_uid).pw_name

    module_env = os.environ.copy()
    module_env["HOME"] = REAL_HOME
    module_env["USER"] = REAL_USER
    module_env["XDG_RUNTIME_DIR"] = f"/run/user/{REAL_USER_UID}"
    module_env["SYNCSMITH_ENV"] = json.dumps(env)

    # Create compiled_files directory if it doesn't exist
    COMPILED_FILES_DIR.mkdir(parents=True, exist_ok=True)

    persistent_module_names = set()
    for module_conf in modules:
        mod_file = module_path / f"{module_conf['name']}.py"
        if not mod_file.exists():
            continue
        module = importlib.import_module(f"modules.{module_conf['name']}")
        meta = getattr(module, "metadata", {})
        if meta.get("persistent_compiled_files", False):
            persistent_module_names.add(module_conf["name"])

    # Clear generated outputs, preserving directories owned by persistent modules.
    for item in COMPILED_FILES_DIR.iterdir():
        if item.name in persistent_module_names:
            continue
        if item.is_file():
            item.unlink()
        elif item.is_dir():
            shutil.rmtree(item)

    # Try to find the DBUS address if it's not in the environment
    if "DBUS_SESSION_BUS_ADDRESS" not in module_env:
        # Common location for user session bus
        bus_path = f"/run/user/{REAL_USER_UID}/bus"
        if os.path.exists(bus_path):
            module_env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus_path}"

    if DIR_OWNER != REAL_USER:
        subprocess.run(["sudo", "-u", DIR_OWNER, "chown", "-R", f":{REAL_USER}", str(ROOT_DIR)], check=True)
        subprocess.run(["sudo", "-u", DIR_OWNER, "chmod", "-R", "g+rwX", str(ROOT_DIR)], check=True)
    for module_conf in modules:
        mod_file = module_path / f"{module_conf['name']}.py"
        if not mod_file.exists():
            print(Fore.RED + f"[ERROR] Unknown module '{module_conf['name']}' — file not found." + Style.RESET_ALL)
            continue
        
        if not module_conf.get("enabled", True):
            print(Fore.YELLOW + f"==> Module '{module_conf['name']}' is disabled in config, skipping." + Style.RESET_ALL)
            continue
            
        module = importlib.import_module(f"modules.{module_conf['name']}")
        classes = [cls for _, cls in inspect.getmembers(module, inspect.isclass) if cls.__module__ == module.__name__]
        
        if not classes:
            print(Fore.YELLOW + f"[WARN] No class found in {module_conf['name']}.py" + Style.RESET_ALL)
            continue

        meta = getattr(module, "metadata", {"name": module_conf["name"]})

        if meta.get("single_instance", True) and module_conf['name'] in initiated_modules:
            print(Fore.YELLOW + f"[WARN] Module '{module_conf['name']}' is single-instance and already initiated, skipping." + Style.RESET_ALL)
            continue
        
        print(Fore.CYAN + f"==> Running module: {module_conf['name']}" + Style.RESET_ALL)

        cmd = [sys.executable, "-c", f"import sys; sys.path.insert(0, '{ROOT_DIR}'); from modules.{module_conf['name']} import *; {classes[0].__name__}().apply({module_conf}, dry_run={dry_run})"]

        expected_user = ("root" if module_conf.get("sudo", False) else REAL_USER)
        if RUNNING_AS != expected_user:
            cmd = ["sudo", "-u", expected_user, "-E"] + cmd
        if module_conf.get("sudo", False) and REAL_USER != "root":
            print(Fore.YELLOW + f"Running module using sudo." + Style.RESET_ALL)

        subprocess.run(cmd, env=module_env, check=True, stdout=sys.stdout.fileno(), stderr=sys.stderr.fileno())        

        initiated_modules.append(module_conf['name'])
    
    _chown_compiled_files(REAL_USER)

def ensure_local_env(env_file, args):
    reset = args.reset_env
    os_info = get_os_release()

    # Auto-filled envdata values
    default_env = {
        "host": os.uname().nodename,
        "os": os_info.get("ID", "unknown"),
        "os_pretty": os_info.get("PRETTY_NAME", "Unknown"),
        "os_version": os_info.get("VERSION_ID", "unknown"),
        "desktop_environment": os.environ.get("DESKTOP_SESSION", "unknown").strip().lower(),
        "install_dir": str(ROOT_DIR),
        "user": os.environ.get("USER", "unknown"),
        "tags": [],
    }

    # Parse additional env vars from command line
    if args.env:
        for item in args.env:
            if "=" not in item:
                print(Fore.YELLOW + f"[WARN] Ignoring invalid env var '{item}' (expected format key=value)" + Style.RESET_ALL)
                continue
            key, value = item.split("=", 1)

            if key.strip() not in default_env:
                print(Fore.YELLOW + f"[WARN] Unrecognized env var '{key.strip()}' provided via command line, skipping." + Style.RESET_ALL)
                continue

            if key.strip() in ["tag", "tags"]:
                default_env["tags"].append(value.strip())
            else:
                default_env[key.strip()] = value.strip()

    # Check if on proxmox host using `os.path.isdir("/etc/pve")` and append 'proxmox' tag
    if os.path.isdir("/etc/pve"):
        default_env["tags"].append("proxmox")
    # Check if on a laptop using `os.path.exists("/sys/class/power_supply/BAT*")` and append 'laptop' tag
    # Check not only BAT0 but any BAT* to cover more hardware variations
    # Use a os.system command to do it more slimly
    if os.system("ls /sys/class/power_supply/BAT* >/dev/null 2>&1") == 0:
        default_env["tags"].append("laptop")

    new_env = None
    if env_file.exists() and not reset:
        with open(env_file) as f:
            new_env = yaml.safe_load(f) or {}
    else:
        print(Fore.YELLOW + "[syncsmith] Creating or refreshing environment file..." + Style.RESET_ALL)
        new_env = {}

    # --- Merge in auto-fill data (don’t overwrite user values) ---
    for key, value in default_env.items():
        if key not in new_env:
            new_env[key] = value

    # --- Merge tags ---
    new_env["tags"] = (new_env.get("tags") or [])
    new_env["tags"].extend(default_env["tags"])
    new_env["tags"] = list(dict.fromkeys(new_env["tags"]))

    # --- Write back to disk ---
    with open(env_file, "w") as f:
        yaml.safe_dump(new_env, f, sort_keys=False)

    return new_env

def main():
    parser = argparse.ArgumentParser(description="Syncsmith — Keep your system configuration in sync")
    parser.add_argument("--dry-run", action="store_true", help="Show actions without applying")
    parser.add_argument("--apply", action="store_true", help="Apply changes")
    parser.add_argument("--yes", "-y", "--auto", action="store_true", help="Use defaults noninteractively")
    parser.add_argument("--reset-env", action="store_true", help="Reset the local environment configuration file")
    parser.add_argument("--user", help="Set the standard user for running modules")
    parser.add_argument("--env", nargs="*", help="Additional environment variables (key=value)")
    args = parser.parse_args()

    environment = ensure_local_env(ENV_FILE, args)
    raw_config = load_yaml(CONFIG_FILE)
    parsed_config = ConditionalConfig.parse(raw_config, environment)
    
    run_modules(parsed_config, environment, args)
    print(Fore.GREEN + "\n[syncsmith] Done." + Style.RESET_ALL)

if __name__ == "__main__":
    main()