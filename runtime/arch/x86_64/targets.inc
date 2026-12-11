; =============================================================================
; Per-OS declarations. AXP_OS is set by each core_*.asm file.
;   Linux:   raw kernel syscalls.
;   macOS:   calls libSystem.
;   Windows: calls kernel32, exports through thunks (boundary_win64.inc).
; =============================================================================
AXP_OS_LINUX    = 1
AXP_OS_WINDOWS  = 2
AXP_OS_MACOS    = 3

macro AXP_EXPORTS
{
    irp name, axp_vm_run, axp_vm_run_ex, axp_vm_run_at, axp_vm_run_func, axp_sys, \
              axp_arena_create, axp_arena_alloc, axp_arena_reset, axp_arena_destroy, \
              axp_fiber_switch, axp_fiber_make, __axp_ffi, \
              axp_code_alloc, axp_code_seal, axp_code_free, \
              axp_uring_init, axp_uring_submit, axp_uring_wait, axp_uring_close
    \{ public name \}
}
