; =============================================================================
; AXP ISA: 45 opcodes, each instruction a fixed 64 bits
;
;   byte 0   byte 1   byte 2   byte 3   byte 4..7
;   [ op ]   [ A  ]   [ B  ]   [ C  ]   [ imm32 (signed) ]
;
; R[x] = virtual register (zval) in the current window.
; Jump target = index of the current instruction + imm32.
; =============================================================================

OP_HALT             = 0     ; stop the VM, return R[A] & 0xFF
OP_NOP              = 1
OP_LOADI            = 2     ; R[A] = int(sign_extend(imm32))
OP_LOADK            = 3     ; R[A] = K[imm32]
OP_MOV              = 4     ; R[A] = R[B]
OP_ADD_I64          = 5     ; R[A] = R[B] + R[C]   (unboxed, wraps on overflow)
OP_SUB_I64          = 6
OP_MUL_I64          = 7
OP_DIV_I64          = 8     ; chia 0 -> AXP_ERR_DIV0
OP_ADD_F64          = 9
OP_SUB_F64          = 10
OP_MUL_F64          = 11
OP_DIV_F64          = 12    ; theo IEEE 754
OP_CMP_EQ           = 13    ; R[A] = bool; compares as f64 if either side is FLOAT
OP_CMP_LT           = 14
OP_CMP_LE           = 15
OP_JMP              = 16
OP_JMP_IF_FALSE     = 17    ; jump if R[A] is falsy (null, 0, 0.0, empty string)
OP_CALL             = 18    ; call the target; callee R0 = caller R[A],
                            ; arguments are in R[A], R[A+1], ...
OP_RET              = 19    ; return R[A]; the caller receives it in register A of OP_CALL
OP_ARENA_NEW        = 20    ; R[A] = new arena of R[B] bytes (null on failure)
OP_ARENA_ALLOC      = 21    ; R[A] = allocate R[C] bytes in arena R[B] (null when full)
OP_ARENA_RESET      = 22    ; B=0: reset arena R[A]; B=1: destroy it, R[A] = null
OP_MEM_LOAD         = 23    ; R[A] = mem[R[B] + imm]; C = width (below)
OP_MEM_STORE        = 24    ; mem[R[A] + imm] = R[B]; C = width
OP_FIBER_SWITCH     = 25    ; C = AXP_FIBER_* mode (below)
OP_SYSCALL          = 26    ; R[A] = AXP_SYS_<imm32>(R[B] .. R[B+C-1])
OP_FFI_CALL         = 27    ; R[A] = (function at R[A])(R[B] .. R[B+C-1])
                            ; imm = AXP_FFI_RET_*

OP_MOD_I64          = 28    ; R[A] = R[B] % R[C], sign of R[B]; mod 0 -> AXP_ERR_DIV0
OP_AND_I64          = 29
OP_OR_I64           = 30
OP_XOR_I64          = 31
OP_SHL_I64          = 32    ; shift count is taken modulo 64
OP_SHR_I64          = 33    ; logical
OP_SAR_I64          = 34    ; arithmetic
OP_I2F              = 35    ; R[A] = float(R[B])
OP_F2I              = 36    ; truncates; saturates out of range, NaN -> 0
OP_ATOMIC_LOAD      = 37    ; R[A] = mem64[R[B] + imm]        (sequentially consistent,
OP_ATOMIC_STORE     = 38    ; mem64[R[A] + imm] = R[B]         address 8-byte aligned,
OP_ATOMIC_CAS       = 39    ; expect R[A], address R[B] + imm, new R[C]; R[A] = old

OP_TAG              = 40    ; R[A] = int: C=0 type of R[B], C=1 its aux (string length)
OP_GLOBAL           = 41    ; C=0: R[A] = G[imm]; C=1: G[imm] = R[B]
OP_MAKE_FUNC        = 42    ; R[A] = function reference to code at R[IP + imm * 8]
OP_THREAD_START     = 43    ; R[A] = worker handle; R[B] function, R[C..C+imm) copied scalar args
OP_THREAD_JOIN      = 44    ; R[A] = result zval, or INT status if the worker failed; R[B] handle

AXP_OP_COUNT        = 45
AXP_GLOBAL_COUNT    = 256   ; VM-wide zval slots, shared by all fibers
AXP_INS_SIZE        = 8

; Widths of MEM_LOAD / MEM_STORE
AXP_W8              = 1     ; load: zero-extend, type INT
AXP_W16             = 2
AXP_W32             = 4
AXP_W64             = 8
AXP_WF64            = 9     ; LOAD only: 8 bytes, type FLOAT
AXP_WZVAL           = 16    ; whole zval

; Modes of OP_FIBER_SWITCH
AXP_FIBER_SPAWN     = 0     ; R[A] = new fiber starting at the target; its R0 = R[B]
AXP_FIBER_SWAP      = 1     ; switch to fiber R[B], sending R[A]; when switched back,
                            ; R[A] = the value sent by the other side
AXP_FIBER_SELF      = 2     ; R[A] = current fiber
AXP_FIBER_FREE      = 3     ; destroy fiber R[B], R[B] = null

; OP_THREAD_JOIN reserves C and imm as zero; the handle can be joined once.

; Encode one instruction (for hand-written bytecode)
macro axp_ins op, a, b, c, imm
{
    db op, a, b, c
    dd imm
}

; Instruction with a label target (JMP, JMP_IF_FALSE, CALL, FIBER spawn)
macro axp_jump op, a, b, c, target
{
    local here
here:
    db op, a, b, c
    dd (target - here) / AXP_INS_SIZE
}
