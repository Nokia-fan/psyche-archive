"""Read-only resource sampling of this process, with explicit missing values."""
import os
import sys
import threading
import time


def sample_process_metrics():
    result = {'pid': os.getpid(), 'sampled_at': time.time(),
              'working_set_bytes': None, 'handle_count': None,
              'python_threads': threading.active_count(), 'errors': []}
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
                (key, ctypes.c_size_t) for key in ('PeakWorkingSetSize', 'WorkingSetSize',
                    'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                    'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
        try:
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            psapi = ctypes.WinDLL('psapi', use_last_error=True)
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            process = kernel.GetCurrentProcess()
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            if psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
                result['working_set_bytes'] = counters.WorkingSetSize
            else:
                result['errors'].append('GetProcessMemoryInfo_failed')
            kernel.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            count = wintypes.DWORD()
            if kernel.GetProcessHandleCount(process, ctypes.byref(count)):
                result['handle_count'] = count.value
            else:
                result['errors'].append('GetProcessHandleCount_failed')
        except Exception as exc:
            result['errors'].append(type(exc).__name__)
    else:
        result['errors'].append('native_resource_sampler_not_implemented_for_platform')
    return result
