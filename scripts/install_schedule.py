"""Print or install local macOS launch agents; explicit opt-in required."""
import argparse
import plistlib
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
p = argparse.ArgumentParser()
p.add_argument('--install', action='store_true')
a = p.parse_args()
for name, weekday, hour in [('collect', 3, 18), ('send', 4, 7)]:
    label = 'jp.kodomonavi.' + name
    path = Path.home() / 'Library/LaunchAgents' / (label + '.plist')
    logs = root / 'logs'
    config = {'Label': label, 'ProgramArguments': ['/bin/bash', str(root/'scripts/weekly.sh'), name], 'StartCalendarInterval': {'Weekday': weekday, 'Hour': hour, 'Minute': 0}, 'StandardOutPath': str(logs/(name+'.log')), 'StandardErrorPath': str(logs/(name+'.error.log'))}
    print(path, config)
    if a.install:
        import os
        logs.mkdir(exist_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        domain = f'gui/{os.getuid()}'
        subprocess.run(['launchctl', 'bootout', domain, str(path)], check=False)
        path.write_bytes(plistlib.dumps(config))
        subprocess.run(['launchctl', 'bootstrap', domain, str(path)], check=True)
