"""Small, safe expression parser/validator for the graphing calculator."""

from __future__ import annotations

import ast
import math
import re
from typing import Any


ALLOWED_FUNCTIONS = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "sqrt": math.sqrt,
    "log": math.log,
    "ln": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "abs": abs,
    "floor": math.floor,
    "ceil": math.ceil,
    "min": min,
    "max": max,
}
CONSTANTS = {"pi": math.pi, "e": math.e}
MAX_EXPRESSION_LENGTH = 500
MAX_EXPRESSIONS = 20


class GraphExpressionError(ValueError):
    pass


def _parse_python(expression: str):
    """Parse a math expression into a restricted Python AST."""
    if not isinstance(expression, str):
        raise GraphExpressionError("Expression must be text.")
    expression = expression.strip()
    if not expression:
        raise GraphExpressionError("Expression is empty.")
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise GraphExpressionError("Expression is too long.")
    normalized = expression.replace("^", "**")
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError as exc:
        raise GraphExpressionError(f"Could not parse expression: {exc.msg}") from exc

    def validate(node: ast.AST) -> None:
        if isinstance(node, ast.Expression):
            validate(node.body)
        elif isinstance(node, ast.Constant):
            if not isinstance(node.value, (int, float)):
                raise GraphExpressionError("Only numeric constants are allowed.")
        elif isinstance(node, ast.Name):
            # Variable names are checked by validate_graph_spec against the
            # declared parameter and x; constants/functions are allowed here.
            if not isinstance(node.id, str) or not node.id:
                raise GraphExpressionError("Invalid variable name.")
        elif isinstance(node, ast.BinOp):
            if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod)):
                raise GraphExpressionError("Operator not allowed.")
            validate(node.left)
            validate(node.right)
        elif isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.UAdd, ast.USub)):
                raise GraphExpressionError("Unary operator not allowed.")
            validate(node.operand)
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in ALLOWED_FUNCTIONS:
                raise GraphExpressionError("Function not allowed.")
            if node.keywords:
                raise GraphExpressionError("Keyword arguments are not allowed.")
            for argument in node.args:
                validate(argument)
        else:
            raise GraphExpressionError("Expression contains a disallowed construct.")

    validate(tree)
    return tree


def evaluate_python(expression: str, variables: dict[str, float]) -> float:
    tree = _parse_python(expression)
    allowed_names = set(CONSTANTS) | set(ALLOWED_FUNCTIONS) | set(variables)

    def evaluate(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in variables:
                return float(variables[node.id])
            if node.id in CONSTANTS:
                return float(CONSTANTS[node.id])
            raise GraphExpressionError(f"Unknown name: {node.id}")
        if isinstance(node, ast.BinOp):
            left = evaluate(node.left)
            right = evaluate(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.Pow):
                return left ** right
            if isinstance(node.op, ast.Mod):
                return left % right
        if isinstance(node, ast.UnaryOp):
            value = evaluate(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.Call):
            function = ALLOWED_FUNCTIONS[node.func.id]
            arguments = [evaluate(argument) for argument in node.args]
            try:
                return float(function(*arguments))
            except (TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
                raise GraphExpressionError(str(exc)) from exc
        raise GraphExpressionError("Unsupported expression.")

    return evaluate(tree)


def _rhs(expression: str) -> str:
    text = (expression or "").strip()
    if "=" in text:
        text = text.split("=", 1)[1]
    return text.strip()


def _number(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise GraphExpressionError(f"{name} must be a number.") from exc
    if not math.isfinite(number):
        raise GraphExpressionError(f"{name} must be finite.")
    return number


def validate_graph_spec(spec: dict[str, Any]) -> None:
    """Validate a graph spec and raise GraphExpressionError when invalid."""
    if not isinstance(spec, dict):
        raise GraphExpressionError("Graph spec must be an object.")
    expressions = spec.get("expressions")
    if not isinstance(expressions, list) or not expressions:
        raise GraphExpressionError("At least one expression is required.")
    if len(expressions) > MAX_EXPRESSIONS:
        raise GraphExpressionError("Too many expressions.")

    parameter = spec.get("parameter") or {}
    param_name = str(parameter.get("name") or "a")
    if not re.fullmatch(r"[A-Za-z_]\w*", param_name):
        raise GraphExpressionError("Parameter name must be a valid identifier.")
    allowed = {"x", param_name, *CONSTANTS}

    x_min = _number(spec.get("xMin"), "xMin")
    x_max = _number(spec.get("xMax"), "xMax")
    y_min = _number(spec.get("yMin"), "yMin")
    y_max = _number(spec.get("yMax"), "yMax")
    if x_max <= x_min:
        raise GraphExpressionError("xMax must be greater than xMin.")
    if y_max <= y_min:
        raise GraphExpressionError("yMax must be greater than yMin.")

    if parameter:
        p_min = _number(parameter.get("min"), "parameter min")
        p_max = _number(parameter.get("max"), "parameter max")
        p_value = _number(parameter.get("value", p_min), "parameter value")
        if p_max < p_min:
            raise GraphExpressionError("Parameter max must be at least min.")
        if not (p_min <= p_value <= p_max):
            raise GraphExpressionError("Parameter value must be within its range.")
        allowed.add(param_name)

    for index, item in enumerate(expressions, start=1):
        if not isinstance(item, dict):
            raise GraphExpressionError(f"Expression {index} must be an object.")
        raw = item.get("expression") or item.get("latex") or ""
        expression = _rhs(str(raw))
        if not expression:
            raise GraphExpressionError(f"Expression {index} has no right-hand side.")
        try:
            tree = _parse_python(expression)
        except GraphExpressionError as exc:
            raise GraphExpressionError(f"Expression {index}: {exc}") from exc

        def names(node: ast.AST) -> set[str]:
            found: set[str] = set()
            if isinstance(node, ast.Name):
                found.add(node.id)
            elif isinstance(node, ast.Call):
                for argument in node.args:
                    found |= names(argument)
            elif isinstance(node, ast.BinOp):
                found |= names(node.left) | names(node.right)
            elif isinstance(node, ast.UnaryOp):
                found |= names(node.operand)
            elif isinstance(node, ast.Expression):
                found |= names(node.body)
            return found

        unknown = names(tree) - allowed
        if unknown:
            raise GraphExpressionError(
                f"Expression {index} uses unknown names: {', '.join(sorted(unknown))}."
            )

        for x in (-10, 0, 10):
            try:
                evaluate_python(expression, {"x": x, param_name: 0})
            except GraphExpressionError:
                # Domain errors at sample points are acceptable; the renderer skips them.
                pass