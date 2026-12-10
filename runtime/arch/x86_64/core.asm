; =============================================================================
; libaxp.so: AXP Runtime Kernel (Tầng 1), Linux x86-64, không libc
; =============================================================================
format ELF64

include 'targets.inc'
AXP_OS = AXP_OS_LINUX

macro TEXT_SECTION { section '.text' executable align 16 }
macro DATA_SECTION { section '.data' writeable align 8 }

include '../../../spec/abi_layout.inc'
include '../../../spec/isa.inc'
include '../../../spec/sys_ids.inc'
include 'hal_regs.inc'

AXP_EXPORTS
public axp_uring_init
public axp_uring_submit
public axp_uring_wait
public axp_uring_close

TEXT_SECTION
include 'core_body.inc'

section '.note.GNU-stack'
