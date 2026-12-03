"""Own an isolated virtual X11 display; never attach to the user's display."""
from contextlib import contextmanager
import os
from pathlib import Path
import select
import shutil
import subprocess


@contextmanager
def virtual_display(output: Path, executable: str | None = None):
    if os.name=='nt':
        # Windows qualification runs in an interactive desktop session; there is
        # no display server to isolate, and DISPLAY is ignored.
        yield ''
        return
    binary=executable or shutil.which('Xvfb')
    if not binary:raise RuntimeError('Xvfb is required for the rendered Linux editor gate')
    read_fd,write_fd=os.pipe()
    env=os.environ.copy()
    if env.get('QUALIFICATION_XVFB_LIBRARY_PATH'):env['LD_LIBRARY_PATH']=env['QUALIFICATION_XVFB_LIBRARY_PATH']
    process=None
    try:
        with (output/'xvfb.log').open('w', encoding='utf-8') as log:
            process=subprocess.Popen([binary,'-displayfd',str(write_fd),'-screen','0','1280x800x24','-nolisten','tcp'],pass_fds=(write_fd,),env=env,stdout=log,stderr=subprocess.STDOUT)
            os.close(write_fd);write_fd=-1
            if not select.select([read_fd],[],[],10)[0]:raise RuntimeError('Isolated X11 display did not start')
            number=os.read(read_fd,32).decode().strip()
            if not number.isdigit():raise RuntimeError('Invalid isolated X11 display identifier')
            yield ':'+number
    finally:
        os.close(read_fd)
        if write_fd>=0:os.close(write_fd)
        if process is not None:
            if process.poll() is None:process.terminate()
            process.wait(timeout=10)
