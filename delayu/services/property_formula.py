"""Безопасный разбор и вычисление формул методик (без eval): арифметика над Decimal.

Допустимо: числа (дробная часть через точку), имена параметров, + - * / **, скобки, сравнения, and/or/not,
«a if условие else b», функции min, max, round, abs.
"""

from __future__ import annotations

import ast
import operator
from decimal import ROUND_HALF_UP, Decimal, DivisionByZero, InvalidOperation

_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_CMP = {
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}


def _round(value, digits=Decimal(0)):
    quant = Decimal(1).scaleb(-int(digits))
    return Decimal(value).quantize(quant, rounding=ROUND_HALF_UP)


_FUNCS = {"min": min, "max": max, "abs": abs, "round": _round}


class FormulaError(ValueError):
    pass


def parse(formula: str) -> ast.Expression:
    text = (formula or "").strip()
    if not text:
        raise FormulaError("Формула пуста")
    if len(text) > 2000:
        raise FormulaError("Формула слишком длинная")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"Синтаксическая ошибка: {exc.msg}") from exc
    for node in ast.walk(tree):
        if isinstance(node, (ast.Expression, ast.Load, ast.operator, ast.cmpop, ast.unaryop, ast.boolop)):
            continue
        if isinstance(node, (ast.BinOp, ast.UnaryOp, ast.Compare, ast.BoolOp, ast.IfExp, ast.Name)):
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
            continue
        raise FormulaError(f"Недопустимый элемент формулы: {type(node).__name__}")
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and type(node.op) not in _BIN:
            raise FormulaError("Недопустимая операция")
        if isinstance(node, ast.UnaryOp) and not isinstance(node.op, (ast.USub, ast.UAdd, ast.Not)):
            raise FormulaError("Недопустимая операция")
    return tree


def names(formula: str) -> set[str]:
    tree = parse(formula)
    funcs = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - funcs


def evaluate(formula: str, values: dict) -> Decimal:
    tree = parse(formula)

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name):
            if node.id not in values or values[node.id] is None:
                raise FormulaError(f"Не задано значение параметра «{node.id}»")
            return Decimal(str(values[node.id]))
        if isinstance(node, ast.UnaryOp):
            operand = ev(node.operand)
            if isinstance(node.op, ast.Not):
                return Decimal(int(not operand))
            return -operand if isinstance(node.op, ast.USub) else operand
        if isinstance(node, ast.BinOp):
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise FormulaError("Слишком большая степень")
            return _BIN[type(node.op)](left, right)
        if isinstance(node, ast.Compare):
            left = ev(node.left)
            for op, comparator in zip(node.ops, node.comparators, strict=True):
                right = ev(comparator)
                if not _CMP[type(op)](left, right):
                    return Decimal(0)
                left = right
            return Decimal(1)
        if isinstance(node, ast.BoolOp):
            results = [ev(v) for v in node.values]
            ok = all(results) if isinstance(node.op, ast.And) else any(results)
            return Decimal(int(ok))
        if isinstance(node, ast.IfExp):
            return ev(node.body) if ev(node.test) else ev(node.orelse)
        if isinstance(node, ast.Call):
            return Decimal(_FUNCS[node.func.id](*[ev(a) for a in node.args]))
        raise FormulaError("Недопустимый элемент формулы")

    try:
        return ev(tree)
    except (DivisionByZero, InvalidOperation, ZeroDivisionError) as exc:
        raise FormulaError("Деление на ноль или недопустимое значение") from exc
    except TypeError as exc:
        raise FormulaError("Неверное число аргументов функции") from exc
