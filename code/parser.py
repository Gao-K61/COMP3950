"""Recursive-descent JACK parser, with an inspectable syntax tree.

The textbook puts all binary operators at one level: expression -> term
(op term)*. The supplied course slides override this by raising * above + and -.
The default combines those rules by raising only * above the textbook level;
all binary operators associate to the left. Unary - and ~ apply to a term.
Higher numbers in the configurable precedence table bind more tightly.
"""

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional, Tuple, Union

from lexer import Lexer, LexicalError, Token, TokenType


TEXTBOOK_PRECEDENCE = {
    "+": 1, "-": 1, "*": 1, "/": 1,
    "&": 1, "|": 1, "<": 1, ">": 1, "=": 1,
}
DEFAULT_PRECEDENCE = {**TEXTBOOK_PRECEDENCE, "*": 2}
PRIMITIVE_TYPES = frozenset({"int", "char", "boolean"})
SUBROUTINES = frozenset({"constructor", "function", "method"})
KEYWORD_CONSTANTS = frozenset({"true", "false", "null", "this"})


@dataclass(frozen=True)
class Node:
    """Grammar node; children are nested nodes or original positioned tokens."""

    kind: str
    children: Tuple[Union["Node", Token], ...]

    def to_dict(self):
        """Build a JSON-compatible tree without recursive Python calls."""
        root = {"kind": self.kind, "children": []}
        pending = [(self, root)]
        while pending:
            node, output = pending.pop()
            for child in node.children:
                if isinstance(child, Node):
                    item = {"kind": child.kind, "children": []}
                    pending.append((child, item))
                else:
                    item = {"kind": "token", "type": child.kind.value,
                            "value": child.value, "lexeme": child.lexeme,
                            "line": child.line, "column": child.column}
                output["children"].append(item)
        return root


class ParseError(Exception):
    """A syntax error, reported in the format of the coursework brief:

        Error, line 103, close to ";", an identifier is expected at this position
    """

    def __init__(self, filename, line, column, near, reason):
        self.filename = filename
        self.line = line
        self.column = column
        self.near = near
        self.reason = reason
        super().__init__(
            'Error, line {}, close to "{}", {}'.format(line, near, reason)
        )


class Parser:
    """Parse one complete class using only the lexer's public token operations.

    Successful repeated parse() calls return the cached tree. After failure,
    repeated calls raise the original error without continuing to scan.
    """

    def __init__(self, lexer: Lexer,
                 precedence: Optional[Mapping[str, int]] = None):
        self.lexer = lexer
        self.precedence = dict(DEFAULT_PRECEDENCE if precedence is None else precedence)
        if (set(self.precedence) != set(DEFAULT_PRECEDENCE) or
                any(type(value) is not int or value < 1
                    for value in self.precedence.values())):
            raise ValueError("precedence must assign a positive integer to every JACK binary operator")
        self._tree = None
        self._failure = None

    @classmethod
    def from_file(cls, path, precedence=None):
        return cls(Lexer.from_file(path, strict_integer_range=True), precedence)

    @classmethod
    def from_source(cls, source, filename="<input>", precedence=None):
        return cls(Lexer(source, filename, strict_integer_range=True), precedence)

    def parse(self) -> Node:
        if self._failure is not None:
            raise self._failure
        if self._tree is not None:
            return self._tree
        try:
            try:
                tree = self._parse_class()
                if self._peek() is not None:
                    self._fail("the end of the file is expected at this position")
            except RecursionError:
                self._fail("the syntax nesting exceeds the supported depth")
        except (ParseError, LexicalError) as error:
            self._failure = error
            raise
        self._tree = tree
        return tree

    def _peek(self):
        return self.lexer.PeekNextToken()

    def _take(self):
        return self.lexer.GetNextToken()

    def _at(self, *values):
        token = self._peek()
        return (token is not None and
                token.kind in (TokenType.KEYWORD, TokenType.SYMBOL) and
                token.value in values)

    def _fail(self, reason):
        token = self._peek()
        if token is None:
            line, column = self.lexer.position
            near = "end of file"
        else:
            line, column, near = token.line, token.column, token.lexeme
        raise ParseError(self.lexer.filename, line, column, near, reason)

    def _expect(self, value):
        if not self._at(value):
            self._fail('"{}" is expected at this position'.format(value))
        return self._take()

    def _identifier(self):
        token = self._peek()
        if token is None or token.kind != TokenType.IDENTIFIER:
            self._fail("an identifier is expected at this position")
        return self._take()

    def _type(self, allow_void=False):
        token = self._peek()
        if (token is not None and
                (token.kind == TokenType.IDENTIFIER or
                 (token.kind == TokenType.KEYWORD and
                  (token.value in PRIMITIVE_TYPES or
                   (allow_void and token.value == "void"))))):
            return self._take()
        self._fail("a type (int, char, boolean{} or a class name) is expected at this position".format(
            ", void" if allow_void else ""))

    def _parse_class(self):
        children = [self._expect("class"), self._identifier(), self._expect("{")]
        while self._at("static", "field"):
            children.append(self._parse_declaration("classVarDec"))
        while self._at(*SUBROUTINES):
            children.append(self._parse_subroutine())
        children.append(self._expect("}"))
        return Node("class", tuple(children))

    def _parse_declaration(self, kind):
        children = [self._take(), self._type(), self._identifier()]
        while self._at(","):
            children.extend([self._take(), self._identifier()])
        children.append(self._expect(";"))
        return Node(kind, tuple(children))

    def _parse_subroutine(self):
        children = [self._take(), self._type(allow_void=True), self._identifier(),
                    self._expect("(")]
        parameters = []
        if not self._at(")"):
            parameters.extend([self._type(), self._identifier()])
            while self._at(","):
                parameters.extend([self._take(), self._type(), self._identifier()])
        children.extend([Node("parameterList", tuple(parameters)), self._expect(")")])
        body = [self._expect("{")]
        while self._at("var"):
            body.append(self._parse_declaration("varDec"))
        body.extend([self._parse_statements(), self._expect("}")])
        children.append(Node("subroutineBody", tuple(body)))
        return Node("subroutineDec", tuple(children))

    def _parse_statements(self):
        children = []
        handlers = {"let": self._parse_let, "if": self._parse_if,
                    "while": self._parse_while, "do": self._parse_do,
                    "return": self._parse_return}
        while not self._at("}") and self._peek() is not None:
            token = self._peek()
            if token.kind != TokenType.KEYWORD or token.value not in handlers:
                self._fail('a statement (let, if, while, do or return) or "}" is expected at this position')
            children.append(handlers[token.value]())
        return Node("statements", tuple(children))

    def _parse_block(self):
        return Node("block", (self._expect("{"), self._parse_statements(),
                              self._expect("}")))

    def _parse_let(self):
        children = [self._expect("let"), self._identifier()]
        if self._at("["):
            children.extend([self._take(), self._parse_expression(), self._expect("]")])
        children.extend([self._expect("="), self._parse_expression(), self._expect(";")])
        return Node("letStatement", tuple(children))

    def _parse_if(self):
        children = [self._expect("if"), self._expect("("), self._parse_expression(),
                    self._expect(")"), self._parse_block()]
        if self._at("else"):
            children.extend([self._take(), self._parse_block()])
        return Node("ifStatement", tuple(children))

    def _parse_while(self):
        return Node("whileStatement", (
            self._expect("while"), self._expect("("), self._parse_expression(),
            self._expect(")"), self._parse_block()))

    def _parse_do(self):
        start = self._expect("do")
        name = self._identifier()
        return Node("doStatement", (start, self._parse_call(name), self._expect(";")))

    def _parse_return(self):
        children = [self._expect("return")]
        if not self._at(";"):
            children.append(self._parse_expression())
        children.append(self._expect(";"))
        return Node("returnStatement", tuple(children))

    def _parse_expression(self, minimum_precedence=1):
        left = self._parse_unary()
        while True:
            token = self._peek()
            if token is None or token.kind != TokenType.SYMBOL:
                break
            priority = self.precedence.get(token.value, 0)
            if priority < minimum_precedence:
                break
            operator = self._take()
            # Exclude equal-priority operators from the right operand. The loop
            # folds them into the left tree, implementing the slides' left-
            # recursive exp/term rules without left-recursive function calls.
            right = self._parse_expression(priority + 1)
            left = Node("binaryExpression", (left, operator, right))
        return left

    def _parse_unary(self):
        operators = []
        while self._at("-", "~"):
            operators.append(self._take())
        operand = self._parse_primary()
        for operator in reversed(operators):
            operand = Node("unaryExpression", (operator, operand))
        return operand

    def _parse_primary(self):
        token = self._peek()
        if token is None:
            self._fail("an expression term is expected at this position")
        if token.kind in (TokenType.INTEGER_CONSTANT, TokenType.STRING_CONSTANT):
            return Node("constant", (self._take(),))
        if token.kind == TokenType.KEYWORD and token.value in KEYWORD_CONSTANTS:
            return Node("constant", (self._take(),))
        if self._at("("):
            return Node("groupExpression", (self._take(), self._parse_expression(),
                                            self._expect(")")))
        if token.kind == TokenType.IDENTIFIER:
            name = self._take()
            if self._at("(", "."):
                return self._parse_call(name)
            if self._at("["):
                return Node("arrayAccess", (name, self._take(), self._parse_expression(),
                                            self._expect("]")))
            return Node("variable", (name,))
        self._fail('an expression term (a constant, variable, call or "(") is expected at this position')

    def _parse_call(self, name):
        children = [name]
        if self._at("."):
            children.extend([self._take(), self._identifier()])
        children.append(self._expect("("))
        arguments = []
        if not self._at(")"):
            arguments.append(self._parse_expression())
            while self._at(","):
                arguments.extend([self._take(), self._parse_expression()])
        children.extend([Node("expressionList", tuple(arguments)), self._expect(")")])
        return Node("subroutineCall", tuple(children))


def format_error(error):
    """Render a parse or lexical error in the format of the coursework brief."""
    if isinstance(error, ParseError):
        return str(error)
    return 'Error, line {}, close to "{}", {}'.format(error.line, error.near, error.reason)


def main():
    cli = argparse.ArgumentParser(description="Check JACK syntax using recursive descent")
    cli.add_argument("path", type=Path, help="a .jack file or a directory of .jack files")
    cli.add_argument("--ast", action="store_true", help="print the syntax tree as JSON")
    args = cli.parse_args()
    if args.path.is_dir():
        files = sorted(args.path.glob("*.jack"))
        if not files:
            cli.error("directory contains no .jack files")
    elif args.path.is_file() and args.path.suffix.lower() == ".jack":
        files = [args.path]
    else:
        cli.error("path must be a .jack file or directory")
    path = None
    try:
        for path in files:
            tree = Parser.from_file(path).parse()
            if args.ast:
                try:
                    output = json.dumps({"file": str(path), "ast": tree.to_dict()})
                except RecursionError:
                    print("{}: syntax tree is too deep for JSON output".format(path),
                          file=sys.stderr)
                    return 1
                print(output)
            else:
                print("{}: syntax OK".format(path))
    except (ParseError, LexicalError) as error:
        print("{}: {}".format(path, format_error(error)), file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
