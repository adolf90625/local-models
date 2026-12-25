"""Read the official signed Strata feed without sharing proxy connections across redirects. Check only."""
from pathlib import Path
import sys, os, runpy, urllib.request,winreg
sys.modules['_wmi']=None
install=Path(os.environ['LOCALAPPDATA'])/'Strata'
root=(install/'terminal/current').resolve()
assert root==install/'terminal/0.1.94', 'This diagnostic is for Strata Control 0.1.94 only.'
sys.path.insert(0,str(root))
from strata_control import transfer
from strata_cli import update_cmd
# Preserve the Strata redirect policy, system proxy, certificate checks and signed feed verifier.
# This private diagnostic process uses standard urllib connections, without the 0.1.94 connection pool.
transfer._opener=urllib.request.build_opener(transfer._PolicyRedirects)
with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Uninstall\Strata') as key:
    version=winreg.QueryValueEx(key,'DisplayVersion')[0]
sys.argv=[str(root/'strata.py'),'update','--check','--app-version',version,'--feed',update_cmd.DEFAULT_FEED,'--output','json']
runpy.run_path(sys.argv[0],run_name='__main__')
