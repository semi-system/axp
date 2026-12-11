; =============================================================================
; AXP ABI layout: source of truth for data layout (all architectures)
; Little-endian, 64-bit aligned
; =============================================================================

; --- zval 16 byte ------------------------------------------------------------
ZVAL_PAYLOAD        = 0         ; u64: int / f64 bits / pointer
ZVAL_TYPE           = 8         ; u32: AXP_T_*
ZVAL_AUX            = 12        ; u32: string length
ZVAL_SIZE           = 16
ZVAL_SHIFT          = 4

AXP_T_NULL          = 0
AXP_T_BOOL          = 1
AXP_T_INT           = 2
AXP_T_FLOAT         = 3
AXP_T_STR           = 4
AXP_T_BUF           = 5
AXP_T_ARRAY         = 6
AXP_T_OBJ           = 7
AXP_T_FUNC          = 8
AXP_T_PTR           = 9
AXP_T_ARENA         = 10        ; handle from OP_ARENA_NEW
AXP_T_FIBER         = 11        ; handle from OP_FIBER_SWITCH
AXP_T_THREAD        = 12        ; handle from OP_THREAD_START

AXP_REG_COUNT       = 256       ; register window; operands are 8 bits, so always in range

; --- Header file .axbc (32 byte) ---------------------------------------------
AXBC_MAGIC          = 0x43425841        ; "AXBC"
AXBC_VERSION        = 1

AXBC_H_MAGIC        = 0         ; u32
AXBC_H_VERSION      = 4         ; u16
AXBC_H_FLAGS        = 6         ; u16
AXBC_H_CONST_COUNT  = 8         ; u32, number of constant zvals
AXBC_H_CODE_COUNT   = 12        ; u32, number of 64-bit instructions
AXBC_H_CONST_OFF    = 16        ; u32, multiple of 8
AXBC_H_CODE_OFF     = 20        ; u32, multiple of 8
AXBC_H_DATA_OFF     = 24        ; u32
AXBC_H_DATA_SIZE    = 28        ; u32
AXBC_HEADER_SIZE    = 32
; AXP_T_STR constants in a file: payload = offset in the data section, aux = length.

; --- Arena header (start of every mapping) ------------------------------------
ARENA_BASE          = 0         ; start of the allocatable area
ARENA_CUR           = 8         ; bump pointer
ARENA_END           = 16        ; end of the mapping
ARENA_MAP_LEN       = 24        ; mapping length (for munmap)
ARENA_NEXT          = 32        ; list of arenas owned by the VM
ARENA_PREV          = 40
ARENA_HEADER_SIZE   = 48
ARENA_ALIGN         = 16

; --- VM Context (RBX) --------------------------------------------------------
CTX_CONSTS          = 0         ; zval* relocated constant pool
CTX_ARENAS          = 8         ; head of the owned-arena list (fibers included)
CTX_CUR             = 16        ; running fiber
CTX_MAIN            = 24        ; root fiber
CTX_IO              = 32        ; zval* from the host (may be 0)
CTX_IO_COUNT        = 40
CTX_GLOBALS         = 48        ; zval[AXP_GLOBAL_COUNT]
CTX_IMAGE           = 56        ; original AXBC image
CTX_IMAGE_LEN       = 64
CTX_ENTRY           = 72        ; 0 = main entry, otherwise validated code pointer
CTX_RESULT          = 80        ; optional zval* for a function-entry return value
CTX_RETURN_VALUE    = 88        ; saved root return value until host registers are copied
CTX_THREADS         = 104       ; native threads owned by this VM
CTX_THREAD_SEQ      = 112       ; sequence number of the last started worker
CTX_SIZE            = 120

; --- VM fiber ----------------------------------------------------------------
FIB_IP              = 0
FIB_REGS            = 8         ; current register window
FIB_FP              = 16        ; next free frame slot
FIB_FRAME_BASE      = 24
FIB_FRAME_END       = 32
FIB_REG_END         = 40
FIB_RESUME          = 48        ; zval* receiving the value when switched back (0 = fresh fiber)
FIB_STATE           = 56        ; 0 = alive, 1 = finished
FIB_SIZE            = 64

FRAME_RET_IP        = 0
FRAME_REGS          = 8
FRAME_SIZE          = 16

MAIN_FRAMES         = 65536
MAIN_REGS           = 262144
FIBER_FRAMES        = 1024
FIBER_REGS          = 8192

; --- io_uring ring managed by the runtime (caller provides AXP_URING_SIZE bytes)
URING_FD            = 0
URING_FLAGS         = 8
URING_SQ_MAP        = 16
URING_SQ_LEN        = 24
URING_CQ_MAP        = 32
URING_CQ_LEN        = 40
URING_SQES          = 48
URING_SQES_LEN      = 56
URING_SQ_HEAD       = 64        ; the slots below are pointers into the ring
URING_SQ_TAIL       = 72
URING_SQ_FLAGS      = 80
URING_SQ_ARRAY      = 88
URING_CQ_HEAD       = 96
URING_CQ_TAIL       = 104
URING_CQES          = 112
URING_SQ_MASK       = 120       ; value
URING_CQ_MASK       = 128       ; value
URING_SQ_ENTRIES    = 136       ; value
AXP_URING_SIZE      = 144

; --- Native worker record (own mapping, owned by the parent VM) ---------------
; A joined record is reused by the next start. The handle zval holds the record
; address and, in aux, the sequence number of that start.
THREAD_NEXT             = 0
THREAD_OS_HANDLE        = 8
THREAD_OS_ID            = 16
THREAD_OS_STACK         = 24
THREAD_IMAGE            = 32
THREAD_IMAGE_LEN        = 40
THREAD_ARGS             = 48
THREAD_ARG_COUNT        = 56
THREAD_ENTRY            = 64
THREAD_STATUS           = 72
THREAD_JOINED           = 80
THREAD_RESULT           = 88
THREAD_SEQ              = 104
THREAD_HEADER_SIZE      = 112
THREAD_RECORD_SIZE      = 4208      ; header + AXP_REG_COUNT argument zvals

; --- FFI return kinds (imm32 of OP_FFI_CALL) ----------------------------------
AXP_FFI_RET_I64     = 0
AXP_FFI_RET_F64     = 1
AXP_FFI_RET_I32     = 2         ; sign-extend EAX
AXP_FFI_MAX_ARGS    = 12

; --- axp_vm_run error codes (negative). Values >= 0 are OP_HALT exit codes ----
AXP_ERR_FORMAT      = -1        ; bad magic / version / section bounds / argument
AXP_ERR_VERIFY      = -2        ; invalid instruction or constant
AXP_ERR_NOMEM       = -3        ; mmap failed
AXP_ERR_DIV0        = -4        ; division by zero
AXP_ERR_STACK       = -5        ; call stack / register stack overflow
AXP_ERR_TYPE        = -6        ; operand is the wrong kind of handle
AXP_ERR_FIBER       = -7        ; switched to a finished fiber / invalid fiber free
AXP_ERR_ALIGN       = -8        ; unaligned atomic access
AXP_ERR_THREAD      = -9        ; invalid native thread handle / thread start or join failure
