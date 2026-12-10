; =============================================================================
; AXP ABI Layout: nguồn chân lý cho layout dữ liệu (mọi kiến trúc)
; Little-Endian, căn chỉnh 64-bit
; =============================================================================

; --- zval 16 byte ------------------------------------------------------------
ZVAL_PAYLOAD        = 0         ; u64: int / bits f64 / con trỏ
ZVAL_TYPE           = 8         ; u32: AXP_T_*
ZVAL_AUX            = 12        ; u32: độ dài chuỗi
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
AXP_T_ARENA         = 10        ; handle của OP_ARENA_NEW
AXP_T_FIBER         = 11        ; handle của OP_FIBER_SWITCH

AXP_REG_COUNT       = 256       ; cửa sổ thanh ghi; toán hạng 8 bit nên trong biên

; --- Header file .axbc (32 byte) ---------------------------------------------
AXBC_MAGIC          = 0x43425841        ; "AXBC"
AXBC_VERSION        = 1

AXBC_H_MAGIC        = 0         ; u32
AXBC_H_VERSION      = 4         ; u16
AXBC_H_FLAGS        = 6         ; u16
AXBC_H_CONST_COUNT  = 8         ; u32, số zval hằng
AXBC_H_CODE_COUNT   = 12        ; u32, số lệnh 64-bit
AXBC_H_CONST_OFF    = 16        ; u32, chia hết cho 8
AXBC_H_CODE_OFF     = 20        ; u32, chia hết cho 8
AXBC_H_DATA_OFF     = 24        ; u32
AXBC_H_DATA_SIZE    = 28        ; u32
AXBC_HEADER_SIZE    = 32
; Hằng AXP_T_STR trong file: payload = offset trong vùng data, aux = độ dài.

; --- Arena header (đầu mỗi mapping) ------------------------------------------
ARENA_BASE          = 0         ; đầu vùng cấp phát
ARENA_CUR           = 8         ; con trỏ bump
ARENA_END           = 16        ; cuối mapping
ARENA_MAP_LEN       = 24        ; độ dài mapping (cho munmap)
ARENA_NEXT          = 32        ; danh sách arena do VM sở hữu
ARENA_PREV          = 40
ARENA_HEADER_SIZE   = 48
ARENA_ALIGN         = 16

; --- VM Context (RBX) --------------------------------------------------------
CTX_CONSTS          = 0         ; zval* constant pool đã relocate
CTX_ARENAS          = 8         ; đầu danh sách arena sở hữu (gồm cả fiber)
CTX_CUR             = 16        ; fiber đang chạy
CTX_MAIN            = 24        ; fiber gốc
CTX_IO              = 32        ; zval* của host (có thể 0)
CTX_IO_COUNT        = 40
CTX_SIZE            = 48

; --- Fiber của VM ------------------------------------------------------------
FIB_IP              = 0
FIB_REGS            = 8         ; cửa sổ thanh ghi hiện tại
FIB_FP              = 16        ; ô frame trống kế tiếp
FIB_FRAME_BASE      = 24
FIB_FRAME_END       = 32
FIB_REG_END         = 40
FIB_RESUME          = 48        ; zval* nhận giá trị khi được chuyển lại (0 = fiber mới)
FIB_STATE           = 56        ; 0 = sống, 1 = đã xong
FIB_SIZE            = 64

FRAME_RET_IP        = 0
FRAME_REGS          = 8
FRAME_SIZE          = 16

MAIN_FRAMES         = 65536
MAIN_REGS           = 262144
FIBER_FRAMES        = 1024
FIBER_REGS          = 8192

; --- Ring io_uring do runtime quản lý (caller cấp AXP_URING_SIZE byte) -------
URING_FD            = 0
URING_FLAGS         = 8
URING_SQ_MAP        = 16
URING_SQ_LEN        = 24
URING_CQ_MAP        = 32
URING_CQ_LEN        = 40
URING_SQES          = 48
URING_SQES_LEN      = 56
URING_SQ_HEAD       = 64        ; các ô dưới là con trỏ vào ring
URING_SQ_TAIL       = 72
URING_SQ_FLAGS      = 80
URING_SQ_ARRAY      = 88
URING_CQ_HEAD       = 96
URING_CQ_TAIL       = 104
URING_CQES          = 112
URING_SQ_MASK       = 120       ; giá trị
URING_CQ_MASK       = 128       ; giá trị
URING_SQ_ENTRIES    = 136       ; giá trị
AXP_URING_SIZE      = 144

; --- Kiểu trả về của FFI (imm32 của OP_FFI_CALL) ------------------------------
AXP_FFI_RET_I64     = 0
AXP_FFI_RET_F64     = 1
AXP_FFI_RET_I32     = 2         ; sign-extend EAX
AXP_FFI_MAX_ARGS    = 12

; --- Mã lỗi của axp_vm_run (âm). Giá trị >= 0 là mã thoát từ OP_HALT ---------
AXP_ERR_FORMAT      = -1        ; magic / version / biên section / tham số sai
AXP_ERR_VERIFY      = -2        ; lệnh hoặc hằng không hợp lệ
AXP_ERR_NOMEM       = -3        ; mmap thất bại
AXP_ERR_DIV0        = -4        ; chia cho 0
AXP_ERR_STACK       = -5        ; tràn call stack / thanh ghi
AXP_ERR_TYPE        = -6        ; toán hạng sai kiểu handle
AXP_ERR_FIBER       = -7        ; chuyển tới fiber đã xong / hủy sai fiber
