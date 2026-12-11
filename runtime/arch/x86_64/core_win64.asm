; =============================================================================
; libaxp.dll: AXP Runtime Kernel, Windows x64. Pure assembly, no C runtime.
; Internally uses System V like the Linux build; the boundaries convert at:
;   - boundary_win64.inc : host (Microsoft x64) -> core
;   - sys_win64.inc, io_iocp.inc : core -> kernel32 / ws2_32
; =============================================================================
format PE64 console DLL

include 'targets.inc'
AXP_OS = AXP_OS_WINDOWS

; The jump table lives in .text; the loader applies the fixups
macro TEXT_SECTION { align 16 }
macro DATA_SECTION { align 8 }

include '../../../spec/abi_layout.inc'
include '../../../spec/isa.inc'
include '../../../spec/sys_ids.inc'
include 'hal_regs.inc'
include 'pe.inc'

section '.text' code readable executable

include 'core_body.inc'
include 'boundary_win64.inc'

section '.data' data readable writeable

wsa_started         dd 0
wsa_data            rb 512
align 8
spawn_table         rq SPAWN_SLOTS * 2          ; (pid, process handle)
arena_pool_lock     dq 0
arena_pool_head     dq 0
arena_pool_bytes    dq 0

section '.idata' import data readable writeable

    PE_IMPORT_ENTRY kernel32_name, kernel32_table
    PE_IMPORT_ENTRY ws2_name, ws2_table
    PE_IMPORT_ENTRY bcrypt_name, bcrypt_table
    dd 0, 0, 0, 0, 0

    PE_IMPORT_TABLE kernel32_table, \
        VirtualAlloc, VirtualFree, VirtualProtect, FlushInstructionCache, \
        CreateFileW, CreateFileMappingW, MapViewOfFile, UnmapViewOfFile, \
        ReadFile, WriteFile, CloseHandle, GetStdHandle, GetLastError, \
        MultiByteToWideChar, WideCharToMultiByte, GetCurrentDirectoryW, \
        CreatePipe, SetCurrentDirectoryW, GetConsoleMode, ExitProcess, OpenProcess, TerminateProcess, \
        CreateIoCompletionPort, GetQueuedCompletionStatus, CancelIoEx, \
        QueryPerformanceCounter, QueryPerformanceFrequency, GetSystemTimeAsFileTime, \
        Sleep, SetFilePointerEx, \
        GetFileInformationByHandle, DeleteFileW, RemoveDirectoryW, \
        CreateDirectoryW, CreateProcessW, WaitForSingleObject, GetExitCodeProcess, \
        CreateEventW, RegisterWaitForSingleObject, UnregisterWaitEx, \
        PostQueuedCompletionStatus, CreateThread

    PE_IMPORT_TABLE ws2_table, WSAStartup, socket, closesocket, ioctlsocket, \
        bind, listen, accept, connect, setsockopt, shutdown, send, recv, WSAGetLastError, \
        WSAEventSelect, WSAEnumNetworkEvents

    PE_IMPORT_TABLE bcrypt_table, BCryptGenRandom

kernel32_name   db 'KERNEL32.dll', 0
ws2_name        db 'WS2_32.dll', 0
bcrypt_name     db 'bcrypt.dll', 0

section '.edata' export data readable

    PE_EXPORTS 'libaxp.dll', \
        '__axp_ffi', w_ffi, \
        'axp_arena_alloc', w_arena_alloc, \
        'axp_arena_create', w_arena_create, \
        'axp_arena_destroy', w_arena_destroy, \
        'axp_arena_reset', w_arena_reset, \
        'axp_code_alloc', w_code_alloc, \
        'axp_code_free', w_code_free, \
        'axp_code_seal', w_code_seal, \
        'axp_fiber_make', w_fiber_make, \
        'axp_fiber_switch', w_fiber_switch, \
        'axp_sys', w_sys, \
        'axp_uring_close', w_uring_close, \
        'axp_uring_init', w_uring_init, \
        'axp_uring_submit', w_uring_submit, \
        'axp_uring_wait', w_uring_wait, \
        'axp_vm_run', w_vm_run, \
        'axp_vm_run_at', w_vm_run_at, \
        'axp_vm_run_ex', w_vm_run_ex, \
        'axp_vm_run_func', w_vm_run_func

section '.reloc' fixups data readable discardable