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

AXP_REG_COUNT       = 256       ; toán hạng 8 bit nên luôn trong biên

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

; --- Arena header ------------------------------------------------------------
ARENA_BASE          = 0         ; đầu vùng cấp phát
ARENA_CUR           = 8         ; con trỏ bump
ARENA_END           = 16        ; cuối mapping
ARENA_MAP_LEN       = 24        ; độ dài mapping (cho munmap)
ARENA_HEADER_SIZE   = 32
ARENA_ALIGN         = 16

; --- VM Context (RBX) --------------------------------------------------------
CTX_CONSTS          = 0         ; zval* constant pool đã relocate
CTX_CODE            = 8         ; đầu vùng code
CTX_SIZE            = 16

; --- Mã lỗi của axp_vm_run (âm). Giá trị >= 0 là mã thoát từ OP_HALT ---------
AXP_ERR_FORMAT      = -1        ; magic / version / biên section sai
AXP_ERR_VERIFY      = -2        ; lệnh hoặc hằng không hợp lệ
AXP_ERR_NOMEM       = -3        ; mmap thất bại
AXP_ERR_UNIMPL      = -4        ; opcode chưa cài đặt ở milestone này
