; =============================================================================
; Bảng import / export PE64 viết tay (FASM xuất thẳng .dll / .exe, không linker)
; =============================================================================

; Một mục trong import directory
macro PE_IMPORT_ENTRY dllname, table
{
    dd 0, 0, 0, rva dllname, rva table
}

; Bảng địa chỉ (IAT) và tên hàm của một DLL; gọi bằng call [tên_hàm]
macro PE_IMPORT_TABLE table, [fn]
{
common
    align 8
table:
forward
local hint
    fn dq rva hint
common
    dq 0
forward
    align 2
hint:
    dw 0
    db `fn, 0
}

; Export directory. Các cặp (tên xuất, nhãn) PHẢI xếp theo thứ tự byte của tên.
macro PE_EXPORTS dllname, [name, target]
{
common
local functions, names, ordinals, count, module, index
    dd 0, 0, 0, rva module, 1, count, count
    dd rva functions, rva names, rva ordinals
functions:
forward
    dd rva target
common
names:
forward
local string
    dd rva string
common
ordinals:
    index = 0
forward
    dw index
    index = index + 1
common
    count = index
module:
    db dllname, 0
forward
string:
    db name, 0
}
