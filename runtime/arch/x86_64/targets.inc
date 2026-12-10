; =============================================================================
; Khai báo chung theo hệ điều hành. AXP_OS do file core_*.asm đặt.
;   Linux:          xuất thẳng tên axp_*, gọi syscall kernel.
;   Windows, macOS: xuất core_axp_* (runtime/pal/exports.c bọc lại thành axp_*),
;                   syscall đi qua axp_pal_sys viết bằng C.
; =============================================================================
AXP_OS_LINUX    = 1
AXP_OS_WINDOWS  = 2
AXP_OS_MACOS    = 3

macro AXP_EXPORTS
{
    irp name, axp_vm_run, axp_vm_run_ex, axp_sys, \
              axp_arena_create, axp_arena_alloc, axp_arena_reset, axp_arena_destroy, \
              axp_fiber_switch, axp_fiber_make, __axp_ffi, \
              axp_code_alloc, axp_code_seal, axp_code_free
    \{
        if AXP_OS = AXP_OS_LINUX
            public name
        else
            public name as 'core_\`name'
        end if
    \}
}
