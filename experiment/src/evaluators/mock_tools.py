"""外部へ接続せず、設問内の状態だけを読み書きする。"""
import ast
import math
import operator
import unicodedata

SPECS = {
    "search_documents": ("検索語で規程や変更文書を取得", ["query"]),
    "get_calendar": ("指定日（YYYY-MM-DD）の予定を取得", ["date"]),
    "calculate": ("数式の四則演算", ["expression"]),
    "read_mock_data": ("キーに対応する値を取得", ["key"]),
    "update_mock_task": ("IDを指定してタスクの状態を更新", ["task_id", "status"]),
    "validate_result": ("文字列を検証し判定名を取得", ["value"]),
}


def tool_schemas(names) -> list[dict]:
    tools = []
    for name in names:
        description, keys = SPECS[name]
        props = {k: {"type": "string"} for k in keys}
        if name == "update_mock_task":
            props["status"]["enum"] = ["未着手", "完了"]
        tools.append({"type": "function", "function": {
            "name": name, "description": description, "parameters": {
                "type": "object", "properties": props, "required": keys, "additionalProperties": False}}})
    return tools


def calculate(expression):
    ops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return (-1 if isinstance(node.op, ast.USub) else 1) * visit(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            return ops[type(node.op)](visit(node.left), visit(node.right))
        raise ValueError("不正な式")

    expression = "".join(unicodedata.normalize("NFKC", expression).split())
    expression = expression.translate(str.maketrans("×÷−", "*/-"))
    if len(expression) > 256:
        raise ValueError("式が長すぎます")
    value = visit(ast.parse(expression, mode="eval").body)
    if not math.isfinite(value):
        raise ValueError("範囲外")
    return value


def invoke(name, args, data, tasks):
    if (name not in SPECS or not isinstance(args, dict) or set(args) != set(SPECS[name][1])
            or not all(isinstance(v, str) for v in args.values())):
        return {"error": "ツール名または引数が不正です"}
    if name == "calculate":
        try:
            return {"result": calculate(args["expression"])}
        except (ArithmeticError, SyntaxError, ValueError):
            return {"error": "計算できません"}
    if name == "update_mock_task":
        if args["task_id"] not in tasks or args["status"] not in ("完了", "未着手"):
            return {"error": "対象または状態が不正です"}
        tasks[args["task_id"]] = args["status"]
        return {"result": args["status"]}
    if name == "validate_result":
        return {"result": "有効" if args["value"] == data.get("valid") else "無効"}
    value = data.get(args[SPECS[name][1][0]], {"error": "該当なし"})
    return value if isinstance(value, dict) else {"result": value}
