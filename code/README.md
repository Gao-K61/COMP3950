# JACK Lexer and Parser

`lexer.py` scans JACK source files and exposes the two required operations:

```python
from lexer import Lexer

lexer = Lexer.from_file("Main.jack")
next_token = lexer.PeekNextToken()  # inspect without consuming
next_token = lexer.GetNextToken()   # consume the same token
```

The methods return `None` at the end of the file. Each `Token` provides
`kind`, `value`, `lexeme`, `line`, `column`, and `reference_line`. String token values omit the
surrounding quotes; all other values match their source text. A lexical error
raises `LexicalError` with a file name, line, column, nearby source text, and
reason. Once an error occurs, later calls raise that same error.

`line` is the physical source line. `reference_line` reproduces the supplied
lexer output files, which count one fewer line after a multi-line `/** ... */`
comment. By default, digit sequences such as `78658996` are classified as
integer tokens to match those files. Pass `strict_integer_range=True` to the
constructor or `from_file` to reject values greater than 32767.

To inspect a source file or all `.jack` files directly inside a directory:

```text
python code/lexer.py path/to/Main.jack
python code/lexer.py path/to/source_directory
python code/lexer.py path/to/Main.jack --format json
```

The default command prints the supplied reference format, including `EOFile`
or `ERR`. `--format json` retains one JSON object per token. The command exits
with status 1 on an error. The parser can import the module directly.

Run the local regression checks with:

```text
python -B -m unittest discover -s code -p "test_*.py"
```

## Parser

`parser.py` implements recursive descent for one JACK class per source file:
class/static/field declarations, constructors/functions/methods, parameters,
local variables, let/if/while/do/return statements, arrays, calls and expressions.

```text
python code/parser.py "test/Lexer Output Files/Main.jack"
python code/parser.py path/to/program_directory
python code/parser.py "test/Lexer Output Files/Main.jack" --ast
```

The default output reports `syntax OK` per successful file. Directory processing
uses sorted `.jack` filenames and stops on the first error, with exit status 1.
The supplied Lexer test directory contains deliberately invalid files and token
fragments; run the seven complete programs individually when checking acceptance.

From Python, with `code` on the import path:

```python
from parser import Parser

tree = Parser.from_file("Main.jack").parse()
print(tree.to_dict())
```

The returned `Node` tree contains grammar nodes and positioned `Token` leaves.
`binaryExpression` children are `(left, operator, right)` and `unaryExpression`
children are `(operator, operand)`, so grouping can be inspected directly.
`--ast` emits this tree as JSON on stdout. This is an optional debugging format;
the coursework materials supplied here do not prescribe a tree output format.

`ParseError` contains `filename`, `line`, `column`, `near`, and `reason`. Its
message follows the format of the coursework brief, for example:

```text
Error, line 4, close to ";", an identifier is expected at this position
```

Every reason names the construct that was expected; at the end of the file the
nearby token is reported as `end of file`. The command line prefixes the message
with the file path and prints lexical errors in the same format, keeping their
original line and reason.
Diagnostics use physical source lines, including at EOF. Repeated `parse()`
calls return the cached tree after success or raise the same error after
failure. Excessive syntax nesting produces a controlled error instead of an
unhandled recursion traceback.

`Parser.from_file` and `Parser.from_source` enable the Lexer's strict integer
range check. `Parser(existing_lexer)` respects the caller's Lexer settings.
The Parser checks syntax; name resolution, type checking and VM generation are
subsequent compiler work.

### Expression precedence and associativity

The supplied COMP3950 slides, especially "Fixing Precedence and Associativity
- Final solution", confirm this arithmetic grammar:

```text
exp    -> exp addop term | term
addop  -> + | -
term   -> term * factor | factor
factor -> ( exp ) | number
```

Thus `+` and `-` have equal precedence, `*` binds more tightly, all three are
left associative, and parentheses override grouping. The parser already follows
these rules. Its loop builds the left subtree incrementally, avoiding direct
left recursion. Equivalently, the arithmetic rules can be written as
`exp -> term { addop term }` and `term -> factor { * factor }`.

For operators not covered by the slides, the implementation follows the
textbook JACK grammar, as requested. Its expression rule is `term (op term)*`,
with all binary operators at the same level; unary operators are `unaryOp term`.
See the authors' [JACK grammar slides, slide 18](https://www.csie.ntu.edu.tw/~cyy/courses/introCS/13fall/lectures/handouts/lec14_compilerI.pdf).

The combined policy starts with the textbook level and raises only `*` to
honour the supplied course slides. This is a combination of the two sources;
the unmodified textbook also puts `*` at the common binary level. In particular,
`/` stays at the common level. The effective policy, from lowest to highest, is:

| Level | Operators | Associativity | Basis |
| --- | --- | --- | --- |
| 1 | `+`, `-`, `/`, `&`, `\|`, `<`, `>`, `=` | Left | Textbook binary level |
| 2 | `*` | Left | Course precedence override |
| 3 | Unary `-`, `~` | Nested from right | Textbook `unaryOp term` |

For example, `a + b / c` groups as `(a + b) / c`, `a | b & c` as
`(a | b) & c`, and `a / b * c` as `a / (b * c)` under the combined policy.

Parentheses override these levels. `DEFAULT_PRECEDENCE` in `parser.py` defines
the binary levels; a complete mapping can also be passed as `precedence=` to
`Parser`, `Parser.from_file`, or `Parser.from_source`. `TEXTBOOK_PRECEDENCE`
provides the unmodified textbook binary policy if explicitly selected.

### Validation

The test suite checks the seven supplied complete programs (`Ball`, `Fraction`,
`List`, `Main`, `PongGame`, `Square`, `SquareGame`), grammar errors, the brief's
error message format, every truncated
token prefix of a representative class, expression grouping, error locations,
propagation of lexical errors, repeated calls, and CLI file/directory behavior.
The Lexer-only fragments are rejected as incomplete classes. Verification has
been performed locally on Windows; the required school Linux run is still pending.
