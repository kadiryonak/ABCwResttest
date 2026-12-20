"""Find and instrument supported Python branch constructs with AST."""

import ast
import inspect
import textwrap
from functools import update_wrapper

from .lines import register_function_lines, statement_lines
from .runtime import (
    _record_boolop,
    _record_chain,
    _record_comparison,
    _record_not,
    _record_truthiness,
    _register_instrumented_function,
    _track_async_for_iterable,
    _track_for_iterable,
    _track_selection,
    _track_while_loop,
)


_AST_OPERATORS = {
    ast.Eq: "eq",
    ast.NotEq: "ne",
    ast.Lt: "lt",
    ast.LtE: "le",
    ast.Gt: "gt",
    ast.GtE: "ge",
    ast.In: "in",
    ast.NotIn: "not_in",
    ast.Is: "is",
    ast.IsNot: "is_not",
}


class _ComparisonTransformer(ast.NodeTransformer):
    def __init__(self, function_name):
        self.count = 0
        self.function_name = function_name
        self.branch_ids = []
        self.prerequisites = {}
        self.guard_stack = []

    def _visit_block(self, statements):
        transformed = []
        for statement in statements:
            result = self.visit(statement)
            if isinstance(result, list):
                transformed.extend(result)
            elif result is not None:
                transformed.append(result)
        return transformed

    @staticmethod
    def _marker_call(marker_name, branch_id):
        return ast.Expr(value=ast.Call(
            func=ast.Name(id=marker_name, ctx=ast.Load()),
            args=[ast.Constant(branch_id)], keywords=[],
        ))

    @staticmethod
    def _wrap_selection(node, branch_ids, marker_name):
        wrapper = ast.With(
            items=[ast.withitem(
                context_expr=ast.Call(
                    func=ast.Name(id="_track_selection", ctx=ast.Load()),
                    args=[ast.Tuple(
                        elts=[ast.Constant(value) for value in branch_ids],
                        ctx=ast.Load(),
                    )], keywords=[],
                ),
                optional_vars=ast.Name(id=marker_name, ctx=ast.Store()),
            )],
            body=[node], type_comment=None,
        )
        return ast.copy_location(wrapper, node)

    @staticmethod
    def _guard_id(test):
        if (isinstance(test, ast.Call)
                and isinstance(test.func, ast.Name)
                and test.func.id in {
                    "_record_comparison", "_record_chain", "_record_boolop",
                    "_record_not", "_record_truthiness",
                }):
            return test.args[0].value
        return None

    @staticmethod
    def _thunk(expression):
        return ast.Lambda(
            args=ast.arguments(
                posonlyargs=[], args=[], vararg=None, kwonlyargs=[],
                kw_defaults=[], kwarg=None, defaults=[],
            ),
            body=expression,
        )

    def _instrument_condition(self, node):
        if isinstance(node, ast.BoolOp):
            kind = "and" if isinstance(node.op, ast.And) else "or"
            branch_id = self._register_branch(kind)
            values = []
            added_guards = 0
            for value in node.values:
                transformed = self._instrument_condition(value)
                values.append(self._thunk(transformed))
                guard_id = self._guard_id(transformed)
                if guard_id is not None:
                    self.guard_stack.append((guard_id, kind == "and"))
                    added_guards += 1
            for _ in range(added_guards):
                self.guard_stack.pop()
            return ast.copy_location(ast.Call(
                func=ast.Name(id="_record_boolop", ctx=ast.Load()),
                args=[ast.Constant(branch_id), ast.Constant(kind), ast.Tuple(
                    elts=values, ctx=ast.Load(),
                )], keywords=[],
            ), node)

        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            branch_id = self._register_branch("not")
            operand = self._instrument_condition(node.operand)
            return ast.copy_location(ast.Call(
                func=ast.Name(id="_record_not", ctx=ast.Load()),
                args=[ast.Constant(branch_id), self._thunk(operand)], keywords=[],
            ), node)

        if isinstance(node, ast.Compare):
            return self.visit(node)

        transformed = self.visit(node)
        branch_id = self._register_branch("truthy")
        return ast.copy_location(ast.Call(
            func=ast.Name(id="_record_truthiness", ctx=ast.Load()),
            args=[ast.Constant(branch_id), transformed], keywords=[],
        ), node)

    def visit_If(self, node):
        node.test = self._instrument_condition(node.test)
        guard_id = self._guard_id(node.test)

        if guard_id is not None:
            self.guard_stack.append((guard_id, True))
        node.body = self._visit_block(node.body)
        if guard_id is not None:
            self.guard_stack.pop()

        if guard_id is not None:
            self.guard_stack.append((guard_id, False))
        node.orelse = self._visit_block(node.orelse)
        if guard_id is not None:
            self.guard_stack.pop()
        return node

    def visit_While(self, node):
        branch_id = self._register_branch("while")
        marker_name = f"__branch_enter_{self.count}"
        node.test = self._instrument_condition(node.test)
        guard_id = self._guard_id(node.test)

        self.guard_stack.append((branch_id, True))
        if guard_id is not None:
            self.guard_stack.append((guard_id, True))
        node.body = self._visit_block(node.body)
        if guard_id is not None:
            self.guard_stack.pop()
        self.guard_stack.pop()

        node.body.insert(0, ast.Expr(value=ast.Call(
            func=ast.Name(id=marker_name, ctx=ast.Load()),
            args=[], keywords=[],
        )))

        if guard_id is not None:
            self.guard_stack.append((guard_id, False))
        node.orelse = self._visit_block(node.orelse)
        if guard_id is not None:
            self.guard_stack.pop()

        wrapper = ast.With(
            items=[ast.withitem(
                context_expr=ast.Call(
                    func=ast.Name(id="_track_while_loop", ctx=ast.Load()),
                    args=[ast.Constant(value=branch_id)], keywords=[],
                ),
                optional_vars=ast.Name(id=marker_name, ctx=ast.Store()),
            )],
            body=[node],
            type_comment=None,
        )
        wrapper = ast.copy_location(wrapper, node)
        if node.orelse:
            else_id = self._register_branch("while_else")
            selection_name = f"__branch_select_{self.count}"
            node.orelse.insert(0, self._marker_call(selection_name, else_id))
            wrapper = self._wrap_selection(wrapper, (else_id,), selection_name)
        return wrapper

    def visit_For(self, node):
        return self._visit_for(node, is_async=False)

    def visit_AsyncFor(self, node):
        return self._visit_for(node, is_async=True)

    def _register_branch(self, kind):
        self.count += 1
        branch_id = f"{self.function_name}:{kind}:{self.count}"
        self.branch_ids.append(branch_id)
        self.prerequisites[branch_id] = tuple(self.guard_stack)
        return branch_id

    @staticmethod
    def _wrap_iterable(branch_id, iterable, is_async):
        tracker = "_track_async_for_iterable" if is_async else "_track_for_iterable"
        return ast.Call(
            func=ast.Name(id=tracker, ctx=ast.Load()),
            args=[ast.Constant(value=branch_id), iterable],
            keywords=[],
        )

    def _visit_for(self, node, is_async):
        branch_id = self._register_branch("async_for" if is_async else "for")
        iterable = self.visit(node.iter)
        node.iter = self._wrap_iterable(branch_id, iterable, is_async)
        self.guard_stack.append((branch_id, True))
        node.body = self._visit_block(node.body)
        self.guard_stack.pop()
        node.orelse = self._visit_block(node.orelse)
        if node.orelse:
            else_id = self._register_branch("for_else")
            selection_name = f"__branch_select_{self.count}"
            node.orelse.insert(0, self._marker_call(selection_name, else_id))
            return self._wrap_selection(node, (else_id,), selection_name)
        return node

    def visit_Match(self, node):
        node.subject = self.visit(node.subject)
        case_ids = []
        for case in node.cases:
            branch_id = self._register_branch("match_case")
            case_ids.append(branch_id)
            if case.guard is not None:
                case.guard = self._instrument_condition(case.guard)
            self.guard_stack.append((branch_id, True))
            case.body = self._visit_block(case.body)
            self.guard_stack.pop()

        marker_name = f"__branch_select_{self.count}"
        for case, branch_id in zip(node.cases, case_ids):
            case.body.insert(0, self._marker_call(marker_name, branch_id))
        return self._wrap_selection(node, case_ids, marker_name)

    def visit_Try(self, node):
        return self._visit_try(node)

    def visit_TryStar(self, node):
        return self._visit_try(node)

    def _visit_try(self, node):
        node.body = self._visit_block(node.body)
        handler_ids = []
        for handler in node.handlers:
            branch_id = self._register_branch("except")
            handler_ids.append(branch_id)
            if handler.type is not None:
                handler.type = self.visit(handler.type)
            self.guard_stack.append((branch_id, True))
            handler.body = self._visit_block(handler.body)
            self.guard_stack.pop()

        node.orelse = self._visit_block(node.orelse)
        else_id = self._register_branch("try_else") if node.orelse else None
        node.finalbody = self._visit_block(node.finalbody)
        branch_ids = handler_ids + ([else_id] if else_id is not None else [])
        if not branch_ids:
            return node

        marker_name = f"__branch_select_{self.count}"
        for handler, branch_id in zip(node.handlers, handler_ids):
            handler.body.insert(0, self._marker_call(marker_name, branch_id))
        if else_id is not None:
            node.orelse.insert(0, self._marker_call(marker_name, else_id))
        return self._wrap_selection(node, branch_ids, marker_name)

    def _visit_comprehension(self, node, element_fields):
        added_guards = 0
        for generator in node.generators:
            iterable = self.visit(generator.iter)
            is_async = bool(generator.is_async)
            kind = "async_comp_for" if is_async else "comp_for"
            branch_id = self._register_branch(kind)
            generator.iter = self._wrap_iterable(branch_id, iterable, is_async)
            self.guard_stack.append((branch_id, True))
            added_guards += 1

            transformed_filters = []
            for condition in generator.ifs:
                condition = self._instrument_condition(condition)
                transformed_filters.append(condition)
                guard_id = self._guard_id(condition)
                if guard_id is not None:
                    self.guard_stack.append((guard_id, True))
                    added_guards += 1
            generator.ifs = transformed_filters

        for field in element_fields:
            setattr(node, field, self.visit(getattr(node, field)))
        for _ in range(added_guards):
            self.guard_stack.pop()
        return node

    def visit_ListComp(self, node):
        return self._visit_comprehension(node, ("elt",))

    def visit_SetComp(self, node):
        return self._visit_comprehension(node, ("elt",))

    def visit_DictComp(self, node):
        return self._visit_comprehension(node, ("key", "value"))

    def visit_GeneratorExp(self, node):
        return self._visit_comprehension(node, ("elt",))

    def visit_Compare(self, node):
        self.generic_visit(node)

        if len(node.ops) > 1 and all(type(op) in _AST_OPERATORS for op in node.ops):
            chain_id = self._register_branch("chain")
            link_ids = []
            operator_names = []
            for op in node.ops:
                kind = _AST_OPERATORS[type(op)]
                link_id = self._register_branch(kind)
                link_ids.append(link_id)
                operator_names.append(kind)
                self.guard_stack.append((link_id, True))
            for _ in link_ids:
                self.guard_stack.pop()
            operands = [node.left, *node.comparators]
            return ast.copy_location(ast.Call(
                func=ast.Name(id="_record_chain", ctx=ast.Load()),
                args=[
                    ast.Constant(chain_id),
                    ast.Tuple(elts=[ast.Constant(value) for value in link_ids], ctx=ast.Load()),
                    ast.Tuple(elts=[ast.Constant(value) for value in operator_names], ctx=ast.Load()),
                    ast.Tuple(elts=[self._thunk(value) for value in operands], ctx=ast.Load()),
                ], keywords=[],
            ), node)

        if len(node.ops) == 1 and type(node.ops[0]) in _AST_OPERATORS:
            operator_name = _AST_OPERATORS[type(node.ops[0])]
            branch_id = self._register_branch(operator_name)
            call = ast.Call(
                func=ast.Name(id="_record_comparison", ctx=ast.Load()),
                args=[
                    ast.Constant(value=branch_id),
                    ast.Constant(value=operator_name),
                    node.left,
                    node.comparators[0],
                ],
                keywords=[],
            )
            return ast.copy_location(call, node)
        return node

    def visit_IfExp(self, node):
        node.test = self._instrument_condition(node.test)
        guard_id = self._guard_id(node.test)
        if guard_id is not None:
            self.guard_stack.append((guard_id, True))
        node.body = self.visit(node.body)
        if guard_id is not None:
            self.guard_stack.pop()
            self.guard_stack.append((guard_id, False))
        node.orelse = self.visit(node.orelse)
        if guard_id is not None:
            self.guard_stack.pop()
        return node

    def visit_Assert(self, node):
        node.test = self._instrument_condition(node.test)
        if node.msg is not None:
            node.msg = self.visit(node.msg)
        return node


def instrument_branches(function):
    """Instrument supported conditions and control-flow constructs."""
    source = textwrap.dedent(inspect.getsource(function))
    tree = ast.parse(source)
    # Compile with the file's real line numbers so line targets match the source.
    ast.increment_lineno(tree, function.__code__.co_firstlineno - 1)
    definition = tree.body[0]
    definition.decorator_list = []
    lines, raise_lines = statement_lines(definition)

    transformer = _ComparisonTransformer(function.__name__)
    tree = transformer.visit(tree)
    if transformer.count == 0:
        raise ValueError("No supported comparison or loop found to instrument")

    # Register this function when its body executes, including async functions.
    # Keep a docstring as the first statement when one is present.
    registration = ast.Expr(value=ast.Call(
        func=ast.Name(id="_register_instrumented_function", ctx=ast.Load()),
        args=[
            ast.Name(id="_instrumented_branch_ids", ctx=ast.Load()),
            ast.Name(id="_instrumented_prerequisites", ctx=ast.Load()),
        ],
        keywords=[],
    ))
    insert_at = int(
        bool(definition.body)
        and isinstance(definition.body[0], ast.Expr)
        and isinstance(definition.body[0].value, ast.Constant)
        and isinstance(definition.body[0].value.value, str)
    )
    definition.body.insert(insert_at, registration)

    ast.fix_missing_locations(tree)
    namespace = dict(function.__globals__)
    namespace["_record_comparison"] = _record_comparison
    namespace["_record_chain"] = _record_chain
    namespace["_record_boolop"] = _record_boolop
    namespace["_record_not"] = _record_not
    namespace["_record_truthiness"] = _record_truthiness
    namespace["_track_for_iterable"] = _track_for_iterable
    namespace["_track_async_for_iterable"] = _track_async_for_iterable
    namespace["_track_while_loop"] = _track_while_loop
    namespace["_track_selection"] = _track_selection
    namespace["_register_instrumented_function"] = _register_instrumented_function
    namespace["_instrumented_branch_ids"] = tuple(transformer.branch_ids)
    namespace["_instrumented_prerequisites"] = transformer.prerequisites
    filename = inspect.getsourcefile(function) or "<instrumented>"
    exec(compile(tree, filename, "exec"), namespace)
    compiled = namespace[function.__name__]
    line_ids = register_function_lines(function.__name__, compiled.__code__,
                                       lines, raise_lines)
    wrapped = update_wrapper(compiled, function)
    wrapped.__line_ids__ = line_ids
    wrapped.__branch_ids__ = tuple(transformer.branch_ids)
    wrapped.__branch_prerequisites__ = transformer.prerequisites
    return wrapped


instrument_comparisons = instrument_branches
