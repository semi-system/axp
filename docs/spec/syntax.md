# AXP Syntax Specification

Status: **normative**, frozen at M0. It derives from PLAN.md §12 and §1. Changes follow RULE.md §8.

Conventions used in this document:
- Grammar uses EBNF: `{ x }` means zero or more, `[ x ]` means optional, `|` separates alternatives, and `"x"` is a literal token.
- "Error" means a compile-time diagnostic. Every diagnostic carries a code and a fix-it (§9).

---

## 1. Design principles

1. **Code reads as English sentences:**
   - `for $p in $particles`, `if $x > 0 and not $done`, `$x as float32`;
   - `if $e is Int($v)`, `for $i in 0 until $n step 4`.
2. **Words for logic, symbols for arithmetic:**
   - logic: `and or not is in as`;
   - arithmetic and bits: `+ - * / % & | ^ ~ << >>`.
3. **`$` removes ambiguity:**
   - `$name` is a variable, a parameter, or a field name at its declaration;
   - a bare `name` is a type, function, module or constant;
   - member access is always `.`, and **no `$` follows the dot**.
4. **There is exactly one way to write each construct.**
5. **Blocks use `{ }` and statements end with `;`.**

---

## 2. Lexical structure

### 2.1 Source text
- **Encoding:** UTF-8. Line endings are LF; CRLF is accepted and normalised. A BOM is an error.
- **Character set:** outside string literals, character literals and comments, the source is ASCII. Anything else is an error.

### 2.2 Whitespace and comments
- Whitespace (space, tab, newline) separates tokens and carries no other meaning.
- **Comment forms:**
  - `// ...` runs to the end of the line;
  - `/* ... */` is a block comment, and **block comments nest**;
  - `/// ...` is a doc comment attached to the next item.

### 2.3 Identifiers and variables
```
ident     = letter { letter | digit | "_" } | "_" letter { letter | digit | "_" } ;
letter    = "A".."Z" | "a".."z" ;
digit     = "0".."9" ;
var_name  = "$" ident ;
wildcard  = "_" ;
```
- An identifier may not contain `__` (two consecutive underscores). That sequence is reserved for name mangling.
- A lone `_` is the wildcard pattern, not an identifier.
- `$self` is a `var_name` implicitly declared in methods.
- **Naming convention** (lint, not an error):
  - types, interfaces and enum variants: `PascalCase`;
  - functions, variables, fields and modules: `snake_case`;
  - constants: `UPPER_SNAKE_CASE`.

### 2.4 Keywords
**Reserved**, never usable as identifiers (35 words):
```
module use function return let var const static struct enum interface private
if else while loop for in break continue match is as and or not
defer errdefer using try catch null true false asm
```

**Contextual keywords** are keywords only in the positions listed here and are ordinary identifiers elsewhere:

| Word | Position |
|---|---|
| `to`, `until`, `step` | Inside a range (§6.4) |
| `temp` | At the start of a statement (`temp { }`) and after `using` |
| `become` | Directly after `return` |
| `volatile` | Directly after `*` in a type |
| `parallel` | Directly before `for` |
| `never` | In type position |

### 2.5 Literals
```
int_lit    = dec_lit | "0x" hex { hex | "_" } | "0b" bin { bin | "_" } | "0o" oct { oct | "_" } ;
dec_lit    = digit { digit | "_" } ;
float_lit  = dec_lit "." dec_lit [ exponent ] | dec_lit exponent ;
exponent   = ( "e" | "E" ) [ "+" | "-" ] dec_lit ;
char_lit   = "'" ( char | escape ) "'" ;
string_lit = '"' { char | escape } '"' ;
escape     = "\n" | "\t" | "\r" | "\0" | "\\" | "\"" | "\'" | "\x" hex hex | "\u{" hex { hex } "}" ;
```
- **Underscores** may separate digits (`1_000_000`), but a literal may not start or end with `_`.
- **Floats:** `1.` and `.5` are errors; write `1.0` and `0.5`.
- **Typing:** numeric literals are untyped until used (§5.6).
- **Characters:** a `char_lit` is a `byte` and must be ASCII.
- **Strings:** a `string_lit` has type `zstring` (NUL-terminated, see `types.md`).
  - Adjacent string literals are concatenated at compile time: `"abc" "def"`.
  - **There is no interpolation:** `$` inside a string is just a character. Writing `"Hi $name"` produces a warning with a fix-it, because it is almost always a habit from other languages.
- **Other literals:** `true`, `false`, `null`.

### 2.6 Operators and punctuation
```
+  -  *  /  %  +%  -%  *%  +|  -|
&  |  ^  ~  <<  >>
== != <  <= >  >=
=  += -= *= /= %= &= |= ^= <<= >>= +%= -%= *%=
.  ?.  ??  =>  :  ;  ,  @  $
(  )  [  ]  {  }  <  >
...           (only in @extern("C") parameter lists)
```
- Tokens follow longest match, so `+%` is one token and `+ %` is two.
- `->`, `::`, `&&`, `||`, `!`, `..`, `#[`, `\` are **not** tokens. Each produces an error with a fix-it (§9).

---

## 3. Files and modules

```
file        = module_decl { use_decl } { item } ;
module_decl = "module" path ";" ;
path        = ident { "." ident } ;
use_decl    = "use" path [ "as" ident ] ";"
            | "use" path "." "{" use_item { "," use_item } [ "," ] "}" ";" ;
use_item    = ident [ "as" ident ] ;
```
- **Module ↔ directory:** module `a.b` is the directory `<root>/a/b/`. Every `.axp` file in that directory must declare the same `module`.
- **`use ... as` aliases:**
  - An alias is visible only in its file. Symbols are always mangled with their original names.
  - Importing two symbols with the same visible name is an error that suggests `as`.
- **Prelude:** the prelude (`prelude.md`) is imported implicitly.
  - Its names cannot be redefined at module scope.
  - They may be shadowed by local variables, since those carry `$`.

---

## 4. Items

```
item        = { attribute } [ "private" ] item_body ;
item_body   = function | struct | enum | interface | const_decl | static_decl | global_asm ;
attribute   = "@" ident [ "(" attr_arg { "," attr_arg } [ "," ] ")" ] ;
attr_arg    = expr | ident ":" expr ;
```
- **Visibility:** items are public program-wide by default; `private` restricts an item to its module.
- **Attributes:** the full list is in `attributes.md`. An unknown attribute is an error.

### 4.1 Functions
```
function       = [ "static" ] "function" ident [ generic_params ] "(" [ params ] ")" [ ":" type ] ( block | ";" ) ;
params         = param { "," param } [ "," ] ;
param          = var_name ":" type [ "=" expr ] | "..." ;
generic_params = "<" generic_param { "," generic_param } ">" ;
generic_param  = ident [ ":" bound { "and" bound } ] | "const" ident ":" type ;
bound          = path [ "<" type_args ">" ] ;
```
- **Return type:** a function without `: type` returns nothing.
- **Bodies:** a body of `;` (no block) is allowed only in `interface` declarations and on `@extern("C")` functions.
- **Variadic `...`:** allowed only as the last parameter of an `@extern("C")` function.
- **Default values:** parameters with defaults must come after all parameters without defaults.
- **Generic parameters** may be types (`T: Shape and Printable`) or compile-time constants (`const N: uint`).
- **Methods:** `static function` is allowed only inside a `struct`. Non-static functions inside a `struct` are methods and receive `$self: *Self`.

### 4.2 Structs
```
struct      = "struct" ident [ generic_params ] [ ":" bound { "," bound } ] "{" { struct_member } "}" ;
struct_member = { attribute } ( field | function ) ;
field       = var_name ":" type [ "=" expr ] ";" ;
```
- **Conformance:** `struct Circle: Shape, Printable { }` declares that the struct implements those interfaces. A missing or mismatched method is an error that lists every gap.
- **Field defaults** must be compile-time constants.
- **Layout attributes** (`@soa`, `@packed`, `@align(N)`) go before `struct`.

### 4.3 Enums
```
enum        = "enum" ident [ generic_params ] [ ":" type ] "{" variant { "," variant } [ "," ] "}" ;
variant     = ident [ "(" field_decl { "," field_decl } [ "," ] ")" ] [ "=" expr ] ;
field_decl  = var_name ":" type ;
```
- **Integer enums:** `enum Op: uint8 { Add = 1, Sub = 2 }` has an explicit integer representation. Variants may carry `= value` but no payload.
- **Payload enums:** without `: type`, variants may carry payloads. The layout is described in `layout.md`.
- **Variant names** are reached as `Type.Variant`. Where the expected type is known (patterns, arguments, returns, initialisers), the bare `Variant` is accepted.

### 4.4 Interfaces
```
interface   = "interface" ident [ generic_params ] "{" { { attribute } function_sig ";" } "}" ;
function_sig = [ "static" ] "function" ident [ generic_params ] "(" [ params ] ")" [ ":" type ] ;
```
- **Dispatch is static only.** Interfaces are used as generic bounds (`<T: Shape>`), and there is no implicit vtable.
- **Interface types:** using an interface as a value type (`$s: Shape`) is an error that suggests a generic parameter.

### 4.5 Constants, globals, module-level asm
```
const_decl  = "const" ident [ ":" type ] "=" expr ";" ;
static_decl = "static" var_name ":" type [ "=" expr ] ";" ;
global_asm  = "global_asm" "(" string_lit ")" ";" ;
```
- **`const`** initialisers must be compile-time evaluable. An untyped `const` keeps its literal untyped (§5.6).
- **`static`** globals are reassignable. Without an initialiser they are zero-initialised (`.bss`).
- **`global_asm`** is a prelude intrinsic, not a keyword.

---

## 5. Types

```
type        = union_type ;
union_type  = prefix_type [ "|" prefix_type ] ;              (* error union, two arms only *)
prefix_type = "?" prefix_type
            | "*" [ "volatile" ] prefix_type
            | "[" [ expr ] "]" prefix_type                  (* [N]T array, []T slice *)
            | "function" "(" [ type { "," type } ] ")" [ ":" type ]
            | "never"
            | path [ "<" type_args ">" ] ;
type_args   = type_arg { "," type_arg } ;
type_arg    = type | expr ;                                 (* const generics, e.g. vec<float32, 8> *)
```

### 5.1 Built-in types
| Type | Meaning |
|---|---|
| `int`, `uint`, `float` | Aliases of `int64`, `uint64` (pointer-sized on 64-bit targets), `float64` |
| `int8 int16 int32 int64`, `uint8 uint16 uint32 uint64`, `float32 float64` | Fixed-width types |
| `bool`, `byte` (= `uint8`) | |
| `string` (= `[]byte`), `zstring` | Byte slice; NUL-terminated literal string |
| `vec<T, N>`, `mask<N>` | SIMD vector and mask |
| `atomic<T>` | Atomic cell (`semantics.md`) |
| `never` | Type of expressions that do not return |

### 5.2 Reading order
Type modifiers come first and read left to right:
- `[]*Particle`: slice of pointers to Particle;
- `?*Node`: optional pointer to Node;
- `*[4]int32`: pointer to an array of 4 int32.

### 5.3 Error unions
- `T|E` is the only use of `|` in types.
  - It has exactly two arms, and `sizeof(E) ≤ 8`.
  - `A|B|C` is an error that suggests a payload `enum`.
- **Placement:** `T|E` may appear as a return type or as a variable/field type.
- **Precedence:** `?` and `*` bind tighter than `|`, so `?*T|E` means `(?*T)|E`.

### 5.4 Optionals
- `?T` holds a `T` or `null`. `?*T` uses the null pointer as its niche.
- Operators: `$a ?? $b` (default) and `$p?.f` (null-safe access, yielding `?F`).

### 5.5 Function pointers
- `function(int, int): int` is the type of a function pointer. Non-capturing anonymous functions have this type.

### 5.6 Untyped literals
- Numeric literals take the type their context expects.
- Without context, an integer literal is `int` and a float literal is `float`.
- A literal that does not fit its target type is an error.

---

## 6. Statements

```
block       = "{" { statement } "}" ;
statement   = let_stmt | var_stmt | assign_stmt | expr_stmt | return_stmt
            | if_stmt | while_stmt | loop_stmt | for_stmt | match_stmt
            | break_stmt | continue_stmt | defer_stmt | using_stmt | temp_stmt | block ;
```

### 6.1 Declarations and assignment
```
let_stmt    = "let" binding ":" type "=" expr ";" | "let" binding "=" expr ";" ;
var_stmt    = "var" binding [ ":" type ] [ "=" expr ] ";" ;
binding     = var_name ;
assign_stmt = place assign_op expr ";" ;
assign_op   = "=" | "+=" | "-=" | "*=" | "/=" | "%=" | "&=" | "|=" | "^=" | "<<=" | ">>=" | "+%=" | "-%=" | "*%=" ;
place       = var_name { "." ident | "[" expr "]" } | "*" unary ;
```
- **Initialisation:**
  - `let` always has an initialiser.
  - `var` with a type but no initialiser is zero-initialised. `var` without both type and initialiser is an error.
- **`let` is immutable:**
  - the binding cannot be reassigned, and fields of a struct value bound with `let` cannot be written;
  - memory reached through a pointer bound with `let` *can* be written (`let $p = alloc(...); $p.x = 1;` is valid).
- **Mutating methods:** a method that writes through `$self` is *mutating*, and the compiler infers this. Calling a mutating method on a `let` struct value is an error that suggests `var`.
- **Undeclared names:** assigning to an undeclared `$name` is an error with the fix-its "declare with `let`/`var`" and "did you mean `$similar`?".
- **Shadowing** a variable in the same block is an error. Shadowing in a nested block is allowed, with a lint warning.
- **Assignment is a statement.** It never appears inside an expression, so `if $x = 5 { }` is an error that suggests `==`.

### 6.2 Expression statements and `return`
```
expr_stmt   = expr ";" ;
return_stmt = "return" [ "become" ] [ expr ] ";" ;
```
- **Discarded values:** an expression statement whose value is neither `void` nor `never` is a lint warning. Discarding a `T|E` value is an error: handle it with `try` or `catch`.
- **`return become f(...);`** is a guaranteed tail call (`semantics.md`). It is an error inside `using`, `temp` or `defer` scopes.

### 6.3 Conditionals and loops
```
if_stmt     = "if" expr block { "else" "if" expr block } [ "else" block ] ;
while_stmt  = [ label ":" ] "while" expr block ;
loop_stmt   = [ label ":" ] "loop" block ;
for_stmt    = [ label ":" ] [ "parallel" ] "for" var_name [ "," var_name ] "in" ( range | expr ) block ;
label       = ident ;
break_stmt  = "break" [ label ] ";" ;
continue_stmt = "continue" [ label ] ";" ;
```
- **Conditions** are plain expressions of type `bool`, with no surrounding parentheses required. Parentheses are allowed, and `axp fmt` removes redundant ones.
- **`for` variables:**
  - `for $v in $xs` binds values;
  - `for $i, $v in $xs` binds index and value;
  - the variables are `let`.
- **`if` is a statement, not an expression.** For a value, use `match` or `select($c, $a, $b)`.

### 6.4 Ranges
```
range       = expr ( "until" | "to" ) expr [ "step" expr ] ;
```
- **The two forms:** `a until b` excludes `b`; `a to b` includes `b`.
- **`step`:** optional, default `1`, and non-zero (checked in debug when not constant). Its sign gives the direction: `for $i in $n to 0 step -1`.
- **Where ranges may appear:** only in `for ... in`, in `match` patterns (`3 to 9 =>`), and after `in` in a condition (`$c in 'a' to 'z'`).
- **Cost:** ranges are not values and never allocate.

### 6.5 `match`
```
match_stmt  = match_expr ;                                  (* no trailing ";" when used as a statement *)
match_expr  = "match" expr "{" match_arm { "," match_arm } [ "," ] "}" ;
match_arm   = pattern "=>" ( expr | block ) | "else" "=>" ( expr | block ) ;
```
- **Exhaustiveness:** a `match` must be exhaustive. `else =>` is the catch-all arm and must come last.
- **Arm results:**
  - when `match` is an expression, every arm yields a value of a common type, or `never`;
  - a block arm used as a value must end in a statement of type `never` (`return`, `break`, `continue`, `panic(...)`).

### 6.6 Patterns
```
pattern     = alt_pattern ;
alt_pattern = single_pattern { "|" single_pattern } ;
single_pattern = literal | literal ( "to" | "until" ) literal
            | wildcard
            | var_name | "&" var_name
            | path [ "(" pattern { "," pattern } [ "," ] ")" ]
            | "null" ;
```
- **Bindings:**
  - `$x` copies the matched value;
  - `&$x` binds a pointer into the scrutinee and requires a place scrutinee (`aliasing.md`);
  - all bindings are `let`.
- **Alternatives:** every alternative in an `|` pattern must bind the same names with the same types.
- **Place scrutinees** (`$v`, `*$p`, `$a[$i]`, `$s.f`) are not copied as a whole.

### 6.7 Scopes: `defer`, `using`, `temp`
```
defer_stmt  = ( "defer" | "errdefer" ) ( block | expr ";" ) ;
using_stmt  = "using" [ "temp" ] expr block ;
temp_stmt   = "temp" block ;
```
- **`defer` and `errdefer`:**
  - `defer` runs when its scope exits;
  - `errdefer` runs only when the scope exits through an error;
  - both run in LIFO order;
  - `try` is an error inside a `defer`/`errdefer` body.
- **`using $alloc { }`** switches the Context allocator for the block. **`using temp $arena { }`** switches the temp arena instead.
- **`temp { }`** frees everything allocated from the temp arena inside the block when the block exits.

---

## 7. Expressions

### 7.1 Precedence (high → low)
| Level | Form | Associativity |
|---|---|---|
| 1 | `e.f`  `e.m(...)`  `f(...)`  `e[i]`  `e?.f`  `name<T>(...)` | left |
| 2 | `-e`  `~e`  `&e`  `*e`  `try e` | prefix |
| 3 | `e as T` | left |
| 4 | `*  /  %  *%` | left |
| 5 | `+  -  +%  -%  +|  -|` | left |
| 6 | `<<  >>` | left |
| 7 | `&` | left |
| 8 | `^` | left |
| 9 | `|` | left |
| 10 | `until`  `to`  `step` (ranges, §6.4) | none |
| 11 | `==  !=  <  <=  >  >=  is  in` | none |
| 12 | `not e` | prefix |
| 13 | `and` | left |
| 14 | `or` | left |
| 15 | `??` | right |
| 16 | `e catch $x => e`  `e catch $x block` | none |

**Notes on the table**
- **`try` binds looser than the postfix chain.** `try $dir.open("a")` parses as `try ($dir.open("a"))`. If an inner call in a chain returns `T|E`, as in `try f().g()` where `f(): T|E`, the result is an error that suggests `(try f()).g()`.
- **Comparisons do not chain:** `$a < $b < $c` is an error.
- **`not` binds looser than comparisons:** `not $a == $b` is `not ($a == $b)`.
- **`&` and `*` prefixes** take a place (`&$x`, `&$a[$i].f`) and a pointer (`*$p`), respectively.

### 7.2 Primary expressions
```
primary     = literal | var_name | path | "(" expr ")"
            | array_lit | call | anon_fn | match_expr | asm_expr ;
array_lit   = "[" [ expr { "," expr } [ "," ] ] "]" ;
call        = postfix "(" [ arg { "," arg } [ "," ] ] ")" ;
arg         = expr | ident ":" expr ;                       (* named argument *)
anon_fn     = "function" "(" [ params ] ")" ( "=>" expr | [ ":" type ] block ) ;
```
- **Struct construction** uses call syntax: `Vec3(1.0, 2.0)` or `Vec3(x: 1.0, y: 2.0)`. Positional arguments must come before named ones.
- **Generic calls** are written `name<T, ...>(...)`. After an identifier without `$`, the parser tries to read `<` type_args `>`.
  - If that succeeds **and** the next token is `(`, `.` or `{`, it is a generic argument list; otherwise `<` is a comparison. So `MAX < N` between constants is a comparison.
  - **"Next token" ignores whitespace:** `max<int64> ($a)` is a generic call, and the decision never depends on spacing.
  - **This rule never changes the meaning of a valid program.** The only competing reading, `A < B > (x)`, is a chained comparison, which is already an error (§7.1).
  - In type position, `<` always opens type arguments.
- **Type-taking intrinsics:** the arguments of `sizeof`, `alignof` and `offsetof` are parsed as types (`sizeof([4]int)`, `offsetof(Vec3.x)`). These prelude names cannot be shadowed.
- **Anonymous functions** may not reference enclosing `$` variables in AXP-core. Capturing with `use (...)` arrives in M14.

### 7.3 Error handling expressions
- `try e`: if `e: T|E` holds an error, run the cleanups and return the error from the enclosing function. The function must return `U|E2` with `E` convertible to `E2`.
- `e catch $err => value`: yields `value` when `e` holds an error.
- `e catch $err { ... }`: the block must end in a `never` statement (`return`, `break`, `continue`, `panic`).

### 7.4 Inline assembly
```
asm_expr    = "asm" "(" string_lit { "," asm_operand } ")" ;
asm_operand = [ ident ":" ] asm_dir "(" asm_reg ")" ( expr | type )
            | "clobber" "(" string_lit { "," string_lit } ")"
            | "options" "(" ident { "," ident } ")"
            | "const" expr | "sym" path ;
asm_dir     = "in" | "out" | "lateout" | "inout" | "inlateout" ;
asm_reg     = ident | string_lit ;                          (* reg class or explicit register *)
```
- `in`, used as an operand direction, is parsed in this position only.
- The full semantics are in `asm.md`.

---

## 8. Formatting (`axp fmt`)
- **One canonical style, no options.** `axp fmt` is idempotent.
- **Layout:** 4-space indentation, a soft line limit of 100 columns, and opening braces on the same line.
- **Rewrites:** `axp fmt` removes redundant parentheses around conditions and adds trailing commas to multi-line lists.
- **Spacing around `<` and `>`:** generic arguments are written tight (`max<int64>(`, `vec<float32, 8>`), and comparison operators get one space on each side (`$a < $b`).

---

## 9. Diagnostics for common habits
Every row is a golden test in `tests/diag/`.

| Input | Diagnostic and fix-it |
|---|---|
| `$x = 1;` (undeclared) | declare with `let $x = 1;` / `var $x = 1;`; "did you mean `$y`?" |
| assignment to a `let` binding | declare it with `var` |
| `&&` `\|\|` `!` | use `and` `or` `not` |
| `->` `::` `\` | use `.` |
| `$user.$name` | no `$` after `.`: `$user.name` |
| `elseif` | `else if` |
| `foreach ($a as $v)` | `for $v in $a` |
| `for (;;)` | `loop { }` |
| `0..10` | `0 until 10` (or `0 to 10`) |
| `#[inline]` | `@inline` |
| `(int)$x` | `$x as int` |
| `i32` `u8` `f32` `usize` | `int32` `uint8` `float32` `uint` |
| `"Hi $name"` | no interpolation: `print("Hi ", $name)` |
| `$a . $b` | no runtime concatenation: `fmt.cat($a, $b)` |
| `new User()` | `User(...)` or `alloc(User(...))` |
| `class Foo` | `struct Foo` |
| `int\|string` | `\|` is only for `T\|E`; use a payload `enum` |
| `throw e;` / `try { } catch` | `return Err.X;`, `try f()`, `f() catch $e { }` |
| `if $x = 5` | `==` |
| `try f().g()` with `f(): T\|E` | `(try f()).g()` |
| `$s: Shape` (interface as value) | `function f<T: Shape>($s: T)` |
| `if (...) stmt;` (no braces) | braces are mandatory |

---

## 10. Spec examples and snippet mode
Every fenced code block tagged `axp` in `docs/spec/*.md`, `PLAN.md` and `README.md` is a parse test (PLAN §8). `tools/run_tests.py` extracts them into `build/spec_examples/` at test time; the extracted files are never committed.
- **Complete files:** a block whose first non-comment line is `module ...;` is extracted as `<doc>-<n>.axp` and must parse as a complete file (§3).
- **Snippets:** any other block is extracted as `<doc>-<n>.axps` and parsed in **snippet mode**, a test-only mode of the parser with two differences:
  - items and statements may be interleaved at the top level;
  - `...` is accepted as a placeholder wherever an expression, a statement, a block body or a list of fields is expected.
- **Error rows:** rows of the diagnostic tables (§9, PLAN §12.7, §12.10) are not code blocks and are not extracted. Statements marked `// ERROR` inside examples must still *parse*; they are expected to fail in Sema, not in the parser.

## 11. Complete example
```axp
module app;

use std.io.{open, read_all};
use std.mem.Arena as Arn;

interface Shape {
    function area(): float;
}

struct Circle: Shape {
    $r: float;
    function area(): float { return PI * $self.r * $self.r; }
}

enum Command {
    Quit,
    Move($dx: int32, $dy: int32),
    Say($text: string),
}

function total<T: Shape>($items: []T): float {
    var $sum = 0.0;
    for $s in $items { $sum += $s.area(); }
    return $sum;
}

function run($cmd: Command): bool {
    match $cmd {
        Quit         => { return false; },
        Move($x, $y) => println("move ", $x, " ", $y),
        Say($t)      => println($t),
    }
    return true;
}

function main(): int32 {
    let $arena = Arn.reserve(1 * GiB);
    defer $arena.release();

    using $arena {
        let $data = read_all("config.txt") catch $e {
            eprintln("cannot read config: ", $e);
            return 1;
        };
        for $i, $line in $data.split("\n") {
            if $line.len == 0 or $line.starts_with("#") { continue; }
            let $n = parse<int>($line.trim()) catch $e => 0;
            println($i, ": ", $n);
        }
    }

    let $shapes = [Circle(1.0), Circle(2.0)];
    println("area = ", total($shapes));
    return 0;
}
```
