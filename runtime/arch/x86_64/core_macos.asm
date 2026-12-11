; =============================================================================
; AXP Runtime Kernel, macOS x86-64. FASM cannot emit Mach-O, so this ELF object
; is converted by tools/elf2macho.axp into assembly for clang (symbols get "_").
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
extrn bind
extrn listen
extrn accept
extrn connect
extrn setsockopt
extrn shutdown
extrn clock_gettime_nsec_np
extrn nanosleep
extrn getentropy
extrn posix_spawn
extrn waitpid
extrn getsockopt
extrn fstat64
extrn unlink
extrn rmdir
extrn mkdir
extrn getcwd
extrn strlen
extrn pipe
extrn chdir
extrn isatty
extrn pthread_create
extrn pthread_join

TEXT_SECTION
include 'core_body.inc'

DATA_SECTION
arena_pool_lock     dq 0
arena_pool_head     dq 0
arena_pool_bytes    dq 0