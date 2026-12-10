; =============================================================================
; Hand-written PE64 import / export tables (FASM emits .dll / .exe directly, no linker)
; =============================================================================

; One entry of the import directory
macro PE_IMPORT_ENTRY dllname, table
{
    dd 0, 0, 0, rva dllname, rva table
}

; Address table (IAT) and function names of one DLL; call with call [function_name]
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

; Export directory. The (export name, label) pairs MUST be sorted by name bytes.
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
