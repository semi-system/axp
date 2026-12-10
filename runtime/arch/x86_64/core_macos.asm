; =============================================================================
; AXP Runtime Kernel, macOS x86-64. FASM không xuất Mach-O nên file ELF này
; được tools/elf2macho.py chuyển thành assembly cho clang (symbol thêm "_").
; =============================================================================
format ELF64

include 'targets.inc'
AXP_OS = AXP_OS_MACOS

macro TEXT_SECTION { section '.text' executable align 16 }
macro DATA_SECTION { section '.data' writeable align 8 }

include '../../../spec/abi_layout.inc'
include '../../../spec/isa.inc'
include '../../../spec/sys_ids.inc'
include 'hal_regs.inc'

AXP_EXPORTS
extrn read
extrn write
extrn openat
extrn close
extrn mmap
extrn munmap
extrn mprotect
extrn _exit
extrn socket
extrn fcntl
extrn kill
extrn __error
extrn lseek
extrn pread
extrn pwrite
extrn kqueue
extrn kevent

TEXT_SECTION
include 'core_body.inc'
