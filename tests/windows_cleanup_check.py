"""Abrupt Windows parent termination must reap its owned worker processes."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import request_bytes, read_reply

def run(server):
    if os.name != 'nt':
        print('SKIP: Windows process cleanup check')
        return
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handles=[]
    with tempfile.TemporaryDirectory() as directory:
        process = subprocess.Popen([str(Path(server).resolve()), '--session', directory], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            process.stdin.write(request_bytes('AUTH admin demo123\nQUEUES')); process.stdin.flush()
            slots=json.loads(read_reply(process.stdout))['slots']
            assert len(slots)==4
            for slot in slots:
                handle=kernel.OpenProcess(0x100000,False,slot['pid'])
                assert handle
                handles.append(handle)
            process.terminate();process.wait(timeout=5)
            assert all(kernel.WaitForSingleObject(handle,5000)==0 for handle in handles), 'orphan worker after server termination'
        finally:
            if process.poll() is None: process.kill();process.wait()
            process.stdin.close();process.stdout.close()
            for handle in handles:kernel.CloseHandle(handle)
    print('PASS: Windows abrupt server exit reaps all four owned workers')
if __name__=='__main__':run(sys.argv[1])
