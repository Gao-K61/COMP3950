"""Parser grammar, grouping, failure and file integration checks."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lexer import Lexer, LexicalError
from parser import DEFAULT_PRECEDENCE, Node, ParseError, Parser


ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "test" / "Lexer Output Files"


def nodes(tree, kind):
    stack = [tree]
    found = []
    while stack:
        node = stack.pop()
        if node.kind == kind:
            found.append(node)
        stack.extend(reversed([child for child in node.children if isinstance(child, Node)]))
    return found


def expression(text, precedence=None):
    tree = Parser.from_source(
        "class X { function int f() { return " + text + "; } }",
        precedence=precedence,
    ).parse()
    return nodes(tree, "returnStatement")[0].children[1]


def grouping(node):
    if node.kind == "binaryExpression":
        left, operator, right = node.children
        return (operator.value, grouping(left), grouping(right))
    if node.kind == "unaryExpression":
        operator, operand = node.children
        return (operator.value, grouping(operand))
    if node.kind == "groupExpression":
        return grouping(node.children[1])
    return node.children[0].value


class ParserTests(unittest.TestCase):
    def test_empty_class_and_repeat_success(self):
        parser = Parser.from_source("class Empty {}")
        tree = parser.parse()
        self.assertEqual(tree.kind, "class")
        self.assertIs(tree, parser.parse())

    def test_declarations_statements_and_expression_forms(self):
        tree = Parser.from_source('''
class Example {
    static int count, total;
    field Array data;
    field char letter;
    field boolean ready;
    constructor Example new(int size, Array items) {
        var int i, j;
        var Example other;
        let data = items;
        let data[1 + i] = other.get(i, size * 2);
        if (true) { do update(); } else { let ready = false; }
        while (~(i > size)) { let i = i + 1; }
        do Output.printString("; return /* text */");
        return this;
    }
    method int get(int i, int fallback) { return data[i]; }
    function void update() { do Example.new(2, null); return; }
}''').parse()
        self.assertEqual(len(nodes(tree, "classVarDec")), 4)
        self.assertEqual(len(nodes(tree, "subroutineDec")), 3)
        self.assertEqual(len(nodes(tree, "varDec")), 2)
        self.assertEqual(len(nodes(tree, "subroutineCall")), 4)
        self.assertEqual(len(nodes(tree, "arrayAccess")), 1)

    def test_empty_lists_and_blocks(self):
        Parser.from_source("class X { function void f() { if(true) {} else {} while(false) {} } }").parse()

    def test_course_arithmetic_grammar(self):
        # Final slide: exp -> exp addop term | term;
        # term -> term '*' factor | factor; factor -> '(' exp ')' | number.
        cases = [
            ("2 + 3 * 4", ("+", "2", ("*", "3", "4"))),
            ("2 * 3 + 4", ("+", ("*", "2", "3"), "4")),
            ("8 - 3 - 2", ("-", ("-", "8", "3"), "2")),
            ("8 - 3 + 2", ("+", ("-", "8", "3"), "2")),
            ("2 * 3 * 4", ("*", ("*", "2", "3"), "4")),
            ("(2 + 3) * 4", ("*", ("+", "2", "3"), "4")),
            ("8 - (3 - 2)", ("-", "8", ("-", "3", "2"))),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(grouping(expression(source)), expected)

    def test_textbook_fallback_binary_grouping(self):
        cases = [
            ("a + b / c", ("/", ("+", "a", "b"), "c")),
            ("a / b + c", ("+", ("/", "a", "b"), "c")),
            ("a / b / c", ("/", ("/", "a", "b"), "c")),
            ("a | b & c", ("&", ("|", "a", "b"), "c")),
            ("a & b | c", ("|", ("&", "a", "b"), "c")),
            ("a < b + c", ("+", ("<", "a", "b"), "c")),
            ("a = b > c", (">", ("=", "a", "b"), "c")),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(grouping(expression(source)), expected)

    def test_course_multiplication_with_textbook_fallback(self):
        cases = [
            ("a / b * c", ("/", "a", ("*", "b", "c"))),
            ("a * b / c", ("/", ("*", "a", "b"), "c")),
            ("a + b * c - d / e", ("/", ("-", ("+", "a", ("*", "b", "c")), "d"), "e")),
            ("a | b * c", ("|", "a", ("*", "b", "c"))),
            ("a < b * c", ("<", "a", ("*", "b", "c"))),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(grouping(expression(source)), expected)

    def test_parentheses_and_unary_grouping(self):
        self.assertEqual(grouping(expression("-(a + b) * ~c")),
                         ("*", ("-", ("+", "a", "b")), ("~", "c")))
        self.assertEqual(grouping(expression("-~a")), ("-", ("~", "a")))
        self.assertEqual(grouping(expression("~a & b")), ("&", ("~", "a"), "b"))
        self.assertEqual(grouping(expression("~(a & b)")), ("~", ("&", "a", "b")))
        self.assertEqual(grouping(expression("a + (b / c)")), ("+", "a", ("/", "b", "c")))

    def test_custom_precedence(self):
        policy = dict(DEFAULT_PRECEDENCE)
        policy["+"] = policy["-"] = 6
        self.assertEqual(grouping(expression("a + b * c", policy)),
                         ("*", ("+", "a", "b"), "c"))

    def test_syntax_error_cases(self):
        cases = [
            ("", '"class"'),
            ('"class" X {}', '"class"'),
            ("class class {}", "identifier"),
            ("class X { field void x; }", "type"),
            ("class X { field int ; }", "identifier"),
            ("class X { field int x,; }", "identifier"),
            ("class X { function void f(void) {} }", "type"),
            ("class X { function void f(int x,) {} }", "type"),
            ("class X { function void f() {} field int x; }", '"}"'),
            ("class X { function void f() { return; var int x; } }", "statement"),
            ("class X { function void f() { let x = ; } }", "expression term"),
            ("class X { function void f() { let a[] = 1; } }", "expression term"),
            ("class X { function void f() { let x = 1 + ; } }", "expression term"),
            ("class X { function void f() { do f(1,); } }", "expression term"),
            ("class X { function void f() { do x; } }", '"("'),
            ("class X { function void f() { do x.(); } }", "identifier"),
            ("class X { function void f() { if(true) return; } }", '"{"'),
            ("class X { function void f() { else {} } }", "statement"),
            ("class X { function void f() { return 1 2; } }", '";"'),
            ("class X {} class Y {}", "end of the file"),
        ]
        for source, reason in cases:
            with self.subTest(source=source):
                with self.assertRaises(ParseError) as caught:
                    Parser.from_source(source).parse()
                self.assertIn(reason, caught.exception.reason)
                self.assertTrue(caught.exception.reason.endswith("at this position"))
                self.assertTrue(caught.exception.near)

    def test_error_message_matches_brief_format(self):
        source = "class X {\n  field int x;\n  method void f() {\n    let 5 = x;\n  }\n}"
        with self.assertRaises(ParseError) as caught:
            Parser.from_source(source).parse()
        self.assertEqual(str(caught.exception),
                         'Error, line 4, close to "5", an identifier is expected at this position')

    def test_first_error_stops_and_is_cached(self):
        parser = Parser.from_source("class X { function void f() { let x = ; @ } }")
        with self.assertRaises(ParseError) as first:
            parser.parse()
        self.assertEqual(first.exception.near, ";")
        with self.assertRaises(ParseError) as second:
            parser.parse()
        self.assertIs(first.exception, second.exception)

    def test_error_uses_physical_lines_and_eof_position(self):
        with self.assertRaises(ParseError) as caught:
            Parser.from_source("/**\r\n doc\r\n */\r\nclass X { field int ; }", "bad.jack").parse()
        self.assertEqual((caught.exception.filename, caught.exception.line,
                          caught.exception.column, caught.exception.near),
                         ("bad.jack", 4, 21, ";"))
        with self.assertRaises(ParseError) as caught:
            Parser.from_source("class X {\n // unfinished\n").parse()
        self.assertEqual((caught.exception.line, caught.exception.column,
                          caught.exception.near), (3, 1, "end of file"))

    def test_lexical_failure_is_preserved(self):
        source = 'class X { function void f() { do x("unfinished'
        lexer = Lexer(source, "bad.jack")
        parser = Parser(lexer)
        with self.assertRaises(LexicalError) as caught:
            parser.parse()
        self.assertEqual(caught.exception.reason, "unterminated string constant")
        with self.assertRaises(LexicalError) as lexer_error:
            lexer.PeekNextToken()
        self.assertIs(caught.exception, lexer_error.exception)

    def test_integer_range_and_trailing_lexical_error(self):
        for source in ("class X { function int f() { return 32768; } }", "class X {} @"):
            with self.subTest(source=source), self.assertRaises(LexicalError):
                Parser.from_source(source).parse()

    def test_every_incomplete_token_prefix_is_rejected(self):
        source = "class X { field int x; function void f(int y) { var int i; let i = y * 2; if(i > 1) { do g(i); } return; } }"
        lexer = Lexer(source)
        tokens = []
        while True:
            token = lexer.GetNextToken()
            if token is None:
                break
            tokens.append(token.lexeme)
        for size in range(len(tokens)):
            with self.subTest(size=size), self.assertRaises(ParseError):
                Parser.from_source(" ".join(tokens[:size])).parse()

    def test_deep_nesting_reports_controlled_error(self):
        source = "class X { function int f() { return " + "(" * 2000 + "1" + ")" * 2000 + "; } }"
        with self.assertRaises(ParseError) as caught:
            Parser.from_source(source).parse()
        self.assertIn("nesting", caught.exception.reason)

    def test_supplied_complete_programs(self):
        for name in ("Ball", "Fraction", "List", "Main", "PongGame", "Square", "SquareGame"):
            with self.subTest(name=name):
                tree = Parser.from_file(FIXTURES / (name + ".jack")).parse()
                self.assertEqual(tree.children[1].value, name)

    def test_supplied_lexer_fragments_are_not_complete_classes(self):
        for name in ("Empty", "IdentifiersOnly", "IntegersOnly", "KeywordsOnly", "OnlyComments"):
            with self.subTest(name=name), self.assertRaises(ParseError):
                Parser.from_file(FIXTURES / (name + ".jack")).parse()

    def test_supplied_lexical_errors_propagate(self):
        cases = {
            "EofInComment": "unterminated block comment",
            "EofInStr": "unterminated string constant",
            "IllegalSymbol": "invalid character in JACK source",
            "NewLineInStr": "newline in string constant",
        }
        for name, reason in cases.items():
            with self.subTest(name=name), self.assertRaises(LexicalError) as caught:
                Parser.from_file(FIXTURES / (name + ".jack")).parse()
            self.assertEqual(caught.exception.reason, reason)

    def test_cli_file_directory_ast_and_failure(self):
        command = [sys.executable, "-B", str(ROOT / "code" / "parser.py")]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "A.jack").write_text("class A {}", encoding="utf-8")
            (path / "B.jack").write_text("class B {}", encoding="utf-8")
            result = subprocess.run(command + [folder, "--ast"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([json.loads(line)["ast"]["children"][1]["value"]
                              for line in result.stdout.splitlines()], ["A", "B"])
            (path / "A.jack").write_text("class A { field int ; }", encoding="utf-8")
            result = subprocess.run(command + [folder], capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn('Error, line 1, close to ";", an identifier is expected at this position',
                          result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            (path / "A.jack").write_text('class A { function void f() { do g("open', encoding="utf-8")
            result = subprocess.run(command + [folder], capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("Error, line 1, close to", result.stderr)
            self.assertIn("unterminated string constant", result.stderr)


if __name__ == "__main__":
    unittest.main()
