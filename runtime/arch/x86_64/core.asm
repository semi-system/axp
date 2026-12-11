; =============================================================================
; libaxp.so: AXP Runtime Kernel (Layer 1), Linux x86-64, no libc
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

TEXT_SECTION
include 'core_body.inc'

DATA_SECTION
arena_pool_lock     dq 0
arena_pool_head     dq 0
arena_pool_bytes    dq 0

section '.note.GNU-stack'