"""Bounded pure-Python AST test interpreter: no exec/eval/import of project code.

This is a deliberately small language subset, not a CPython sandbox or general
test runner. Source is parsed, structurally allowlisted, then evaluated by our
own interpreter over exact built-in primitive values. No attribute access,
reflection, file/network/process API, external modules or object constructors.
Independent user inputs/expected values are required to claim verified results.
"""
from dataclasses import dataclass
import ast
import json
import math
import operator

MAX_SOURCE=16000
MAX_AST=1600
MAX_CASES=16
MAX_CASE_JSON=32000
MAX_STEPS=16000
MAX_LOOP=1000
MAX_CALL_DEPTH=12
MAX_VALUE_DEPTH=10
MAX_VALUE_NODES=1000
MAX_COLLECTION=256
MAX_STRING=4096
MAX_INT_BITS=128
MAX_ARGS=16
MAX_FUNCTIONS=24


class Unsupported(ValueError):
    """Source or operation outside this intentionally finite language."""
class BudgetExceeded(Unsupported):
    pass


def _name(name):
    if type(name) is not str or not name.isidentifier() or name.startswith("_") or len(name)>64:
        raise Unsupported("unsupported identifier")
    return name


def _value(value,depth=0,count=None):
    """Exact primitive types only; never call arbitrary object methods."""
    if count is None:count=[0]
    count[0]+=1
    if depth>MAX_VALUE_DEPTH or count[0]>MAX_VALUE_NODES:raise BudgetExceeded("value nesting/size limit")
    t=type(value)
    if value is None or t is bool:return value
    if t is int:
        if value.bit_length()>MAX_INT_BITS:raise BudgetExceeded("integer size limit")
        return value
    if t is float:
        if not math.isfinite(value) or abs(value)>1e100:raise BudgetExceeded("finite numeric range limit")
        return value
    if t is str:
        if len(value)>MAX_STRING:raise BudgetExceeded("string length limit")
        return value
    if t in (list,tuple):
        if len(value)>MAX_COLLECTION:raise BudgetExceeded("collection length limit")
        for item in value:_value(item,depth+1,count)
        return value
    if t is dict:
        if len(value)>MAX_COLLECTION:raise BudgetExceeded("dictionary length limit")
        for k,v in value.items():
            if type(k) is not str:raise Unsupported("dictionary keys must be strings")
            _value(k,depth+1,count);_value(v,depth+1,count)
        return value
    raise Unsupported("only exact primitive data supported")


def _literal(node):
    if isinstance(node,ast.Constant):return _value(node.value)
    if isinstance(node,(ast.Tuple,ast.List)):
        values=[_literal(v) for v in node.elts]
        return _value(tuple(values) if isinstance(node,ast.Tuple) else values)
    if isinstance(node,ast.Dict):
        result={}
        for k,v in zip(node.keys,node.values):
            key=_literal(k)
            if type(key) is not str or key in result:raise Unsupported("dictionary keys must be unique strings")
            result[key]=_literal(v)
        return _value(result)
    if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub)):
        v=_literal(node.operand)
        if type(v) not in (int,float):raise Unsupported("literal sign requires a number")
        return _value(v if isinstance(node.op,ast.UAdd) else -v)
    raise Unsupported("expected a bounded literal")


def _parse(source):
    if type(source) is not str or not source.strip() or len(source)>MAX_SOURCE or len(source.encode("utf-8"))>MAX_SOURCE:
        raise Unsupported("source size limit or empty source")
    try:tree=ast.parse(source)
    except (SyntaxError,RecursionError,MemoryError,ValueError) as exc:
        raise Unsupported("source cannot be parsed as bounded Python syntax") from exc
    nodes=list(ast.walk(tree))
    if len(nodes)>MAX_AST:raise BudgetExceeded("syntax tree limit")
    return tree,nodes


BUILTINS=frozenset({"len","abs","round","sum","min","max","range","enumerate","zip","sorted",
                    "reversed","all","any","int","float","str","bool","list","tuple","pow"})
ALLOWED_AST={
    ast.Module,ast.FunctionDef,ast.arguments,ast.arg,ast.Return,ast.Assign,ast.AnnAssign,ast.AugAssign,
    ast.If,ast.For,ast.While,ast.Break,ast.Continue,ast.Pass,ast.Expr,ast.Assert,
    ast.Constant,ast.Name,ast.List,ast.Tuple,ast.Dict,ast.UnaryOp,ast.BinOp,ast.BoolOp,ast.Compare,
    ast.IfExp,ast.Subscript,ast.Slice,ast.Call,
    ast.Load,ast.Store,ast.Add,ast.Sub,ast.Mult,ast.Div,ast.FloorDiv,ast.Mod,ast.Pow,
    ast.UAdd,ast.USub,ast.Not,ast.And,ast.Or,ast.Eq,ast.NotEq,ast.Lt,ast.LtE,ast.Gt,ast.GtE,
    ast.In,ast.NotIn,ast.Is,ast.IsNot,
}
TYPE_NAMES={"int","float","str","bool","list","tuple","dict"}


def _annotation(node):
    if node is None:return
    if isinstance(node,ast.Name) and node.id in TYPE_NAMES:return
    if isinstance(node,ast.Constant) and node.value is None:return
    if isinstance(node,ast.Subscript) and isinstance(node.value,ast.Name) and node.value.id in {"list","tuple","dict"}:
        bits=node.slice.elts if isinstance(node.slice,ast.Tuple) else [node.slice]
        for bit in bits:_annotation(bit)
        return
    raise Unsupported("unsupported type annotation")


def _target_names(node):
    if isinstance(node,ast.Name):return [_name(node.id)]
    if isinstance(node,(ast.Tuple,ast.List)):
        names=[]
        for t in node.elts:names.extend(_target_names(t))
        if not names or len(set(names))!=len(names):raise Unsupported("invalid unpacking target")
        return names
    raise Unsupported("only local variable assignments, no object mutation")


@dataclass(frozen=True)
class Function:
    name:str
    params:tuple
    defaults:tuple
    body:tuple


class Program:
    def __init__(self,source):
        tree,nodes=_parse(source)
        functions={};constants={};top=set(tree.body)
        for item in tree.body:
            if isinstance(item,ast.FunctionDef):
                name=_name(item.name)
                if name in functions or name in BUILTINS:raise Unsupported("duplicate/reserved function")
                if item.decorator_list or getattr(item,"type_params",[]):raise Unsupported("decorators/type parameters not supported")
                a=item.args
                if a.vararg or a.kwarg or a.kwonlyargs or a.kw_defaults:
                    raise Unsupported("only positional parameters supported")
                params=tuple(_name(p.arg) for p in (*a.posonlyargs,*a.args))
                if len(params)>MAX_ARGS or len(set(params))!=len(params):raise Unsupported("invalid parameters")
                for p in (*a.posonlyargs,*a.args):_annotation(p.annotation)
                _annotation(item.returns)
                defaults=tuple(_literal(v) for v in a.defaults)
                functions[name]=Function(name,params,defaults,tuple(item.body))
            elif isinstance(item,ast.Assign) and len(item.targets)==1 and isinstance(item.targets[0],ast.Name):
                name=_name(item.targets[0].id)
                if name in constants or name in BUILTINS:raise Unsupported("duplicate/reserved constant")
                constants[name]=_literal(item.value)
            elif isinstance(item,ast.AnnAssign) and isinstance(item.target,ast.Name) and item.value is not None:
                name=_name(item.target.id);_annotation(item.annotation)
                if name in constants or name in BUILTINS:raise Unsupported("duplicate/reserved constant")
                constants[name]=_literal(item.value)
            elif isinstance(item,ast.Expr) and isinstance(item.value,ast.Constant) and type(item.value.value) is str:
                _value(item.value.value) # docstring only, not evaluated
            else:raise Unsupported("module may contain only pure functions, literal constants and docstrings")
        if not functions or len(functions)>MAX_FUNCTIONS or not set(functions).isdisjoint(constants):
            raise Unsupported("no supported functions, or conflicting function names")
        reserved=set(functions)|BUILTINS|set(constants)
        for f in functions.values():
            if reserved.intersection(f.params):raise Unsupported("parameters may not shadow functions/builtins/constants")
        for node in nodes:
            if type(node) not in ALLOWED_AST:
                raise Unsupported("syntax not in pure subset: "+type(node).__name__)
            if isinstance(node,ast.FunctionDef) and node not in top:raise Unsupported("nested functions unsupported")
            if isinstance(node,ast.Constant):_value(node.value)
            if isinstance(node,ast.Name):_name(node.id)
            if isinstance(node,ast.Call):
                if not isinstance(node.func,ast.Name) or node.func.id not in (set(functions)|BUILTINS) or node.keywords or len(node.args)>MAX_ARGS:
                    raise Unsupported("only named allowlisted pure calls, positional arguments")
            if isinstance(node,(ast.Assign,ast.AnnAssign,ast.AugAssign,ast.For)) and node not in top:
                targets=node.targets if isinstance(node,ast.Assign) else [node.target]
                for target in targets:
                    if reserved.intersection(_target_names(target)):
                        raise Unsupported("assignment may not shadow functions/builtins/constants")
                if isinstance(node,ast.AugAssign) and not isinstance(node.target,ast.Name):raise Unsupported("augmented assignment to name only")
                if isinstance(node,ast.AnnAssign):
                    if node.value is None:raise Unsupported("annotation requires value")
                    _annotation(node.annotation)
            if isinstance(node,ast.Dict) and any(k is None for k in node.keys):raise Unsupported("dictionary unpacking unsupported")
            if isinstance(node,ast.Subscript) and not isinstance(node.ctx,ast.Load):raise Unsupported("object mutation unsupported")
        self.functions=functions;self.constants=constants


def _number(v):
    if type(v) not in (int,float):raise Unsupported("arithmetic requires numbers")
    return v


def _integer(v):
    if type(v) is not int:raise Unsupported("expected integer")
    return v


def _sequence(v):
    if type(v) in (list,tuple,str):return v
    if type(v) is dict:return tuple(v.keys())
    raise Unsupported("expected bounded iterable")


def _bin(op,a,b):
    if isinstance(op,ast.Add) and type(a) is type(b) and type(a) in (str,list,tuple):
        limit=MAX_STRING if type(a) is str else MAX_COLLECTION
        if len(a)+len(b)>limit:raise BudgetExceeded("concatenation size limit")
        return _value(a+b)
    if isinstance(op,ast.Mult):
        if type(a) is int and type(b) in (str,list,tuple):a,b=b,a
        if type(a) in (str,list,tuple) and type(b) is int:
            limit=MAX_STRING if type(a) is str else MAX_COLLECTION
            if len(a)*max(0,b)>limit:raise BudgetExceeded("repeat size limit")
            # Python may reject huge negative/zero factors even with tiny data.
            if abs(b)>MAX_STRING:raise BudgetExceeded("repeat factor limit")
            return _value(a*b)
    a,b=_number(a),_number(b)
    if isinstance(op,ast.Pow):
        b=_integer(b)
        if abs(b)>32 or type(a) is int and b>0 and a.bit_length()*b>MAX_INT_BITS+1:
            raise BudgetExceeded("power exponent/size limit")
        return _value(a**b)
    ops={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,
         ast.Div:operator.truediv,ast.FloorDiv:operator.floordiv,ast.Mod:operator.mod}
    fn=ops.get(type(op))
    if fn is None:raise Unsupported("arithmetic operation unsupported")
    return _value(fn(a,b))


def _cmp(op,a,b):
    if isinstance(op,(ast.Is,ast.IsNot)):
        if a is not None and b is not None and type(a) is not bool and type(b) is not bool:
            raise Unsupported("identity comparison only for None/boolean")
        return (a is b) if isinstance(op,ast.Is) else (a is not b)
    if isinstance(op,(ast.In,ast.NotIn)):
        sequence=_sequence(b)
        found=a in sequence
        return found if isinstance(op,ast.In) else not found
    if isinstance(op,ast.Eq):return a==b
    if isinstance(op,ast.NotEq):return a!=b
    if not (type(a) in (int,float) and type(b) in (int,float) or type(a) is type(b) is str):
        raise Unsupported("ordering only for numbers or strings")
    ops={ast.Lt:operator.lt,ast.LtE:operator.le,ast.Gt:operator.gt,ast.GtE:operator.ge}
    return ops[type(op)](a,b)


class _Return(Exception):
    def __init__(self,value):self.value=value
class _Break(Exception):pass
class _Continue(Exception):pass


class Runtime:
    def __init__(self,program,cancelled=lambda:False):
        self.program=program;self.cancelled=cancelled
        self.steps=0;self.loops=0;self.depth=0
    def tick(self,n=1):
        self.steps+=n
        if self.steps>MAX_STEPS:raise BudgetExceeded("execution step budget exceeded")
        if self.steps%32==0 and self.cancelled():raise BudgetExceeded("cancelled during pure-function interpretation")
    def loop(self):
        self.tick();self.loops+=1
        if self.loops>MAX_LOOP:raise BudgetExceeded("loop iteration budget exceeded")
    def call(self,name,args):
        self.tick()
        if name in BUILTINS:return _value(self.builtin(name,args))
        f=self.program.functions.get(name)
        if f is None:raise Unsupported("function not defined in supplied source")
        if not len(f.params)-len(f.defaults)<=len(args)<=len(f.params):raise Unsupported("incorrect positional argument count")
        if self.depth>=MAX_CALL_DEPTH:raise BudgetExceeded("function recursion depth limit")
        supplied=list(args)
        if len(supplied)<len(f.params):supplied.extend(f.defaults[-(len(f.params)-len(supplied)):])
        env=dict(zip(f.params,(_value(v) for v in supplied)))
        self.depth+=1
        try:
            self.block(f.body,env)
            return None
        except _Return as exc:return _value(exc.value)
        except (_Break,_Continue):raise Unsupported("loop control escaped function")
        finally:self.depth-=1
    def lookup(self,name,env):
        if name in env:return env[name]
        if name in self.program.constants:return self.program.constants[name]
        raise Unsupported("unknown or uninitialized local name: "+name)
    def bind_target(self,target,val,env):
        _value(val)
        if isinstance(target,ast.Name):env[target.id]=val;return
        seq=_sequence(val)
        if len(seq)!=len(target.elts):raise Unsupported("unpacking length mismatch")
        for node,item in zip(target.elts,seq):self.bind_target(node,item,env)
    def block(self,stmts,env):
        for statement in stmts:self.statement(statement,env)
    def statement(self,node,env):
        self.tick()
        if isinstance(node,ast.Return):raise _Return(self.expr(node.value,env) if node.value is not None else None)
        if isinstance(node,ast.Assign):
            value=self.expr(node.value,env)
            for target in node.targets:self.bind_target(target,value,env)
        elif isinstance(node,ast.AnnAssign):self.bind_target(node.target,self.expr(node.value,env),env)
        elif isinstance(node,ast.AugAssign):self.bind_target(node.target,_bin(node.op,self.lookup(node.target.id,env),self.expr(node.value,env)),env)
        elif isinstance(node,ast.If):self.block(node.body if self.expr(node.test,env) else node.orelse,env)
        elif isinstance(node,ast.For):
            broken=False
            for value in _sequence(self.expr(node.iter,env)):
                self.loop();self.bind_target(node.target,value,env)
                try:self.block(node.body,env)
                except _Continue:continue
                except _Break:broken=True;break
            if not broken:self.block(node.orelse,env)
        elif isinstance(node,ast.While):
            broken=False
            while self.expr(node.test,env):
                self.loop()
                try:self.block(node.body,env)
                except _Continue:continue
                except _Break:broken=True;break
            if not broken:self.block(node.orelse,env)
        elif isinstance(node,ast.Break):raise _Break()
        elif isinstance(node,ast.Continue):raise _Continue()
        elif isinstance(node,ast.Assert):
            if not self.expr(node.test,env):raise ArithmeticError("pure function assertion failed")
        elif isinstance(node,ast.Expr):self.expr(node.value,env)
        elif isinstance(node,ast.Pass):pass
        else:raise Unsupported("unsupported statement")
    def expr(self,node,env):
        self.tick()
        if isinstance(node,ast.Constant):return _value(node.value)
        if isinstance(node,ast.Name):return self.lookup(node.id,env)
        if isinstance(node,(ast.List,ast.Tuple)):
            vals=[self.expr(v,env) for v in node.elts]
            return _value(tuple(vals) if isinstance(node,ast.Tuple) else vals)
        if isinstance(node,ast.Dict):
            result={}
            for key,value in zip(node.keys,node.values):
                k=self.expr(key,env)
                if type(k) is not str or k in result:raise Unsupported("dictionary keys must be unique strings")
                result[k]=self.expr(value,env)
            return _value(result)
        if isinstance(node,ast.UnaryOp):
            val=self.expr(node.operand,env)
            if isinstance(node.op,ast.Not):return not val
            return _value(+_number(val) if isinstance(node.op,ast.UAdd) else -_number(val))
        if isinstance(node,ast.BinOp):return _bin(node.op,self.expr(node.left,env),self.expr(node.right,env))
        if isinstance(node,ast.BoolOp):
            current=self.expr(node.values[0],env)
            for n in node.values[1:]:
                if isinstance(node.op,ast.And) and not current or isinstance(node.op,ast.Or) and current:return current
                current=self.expr(n,env)
            return current
        if isinstance(node,ast.Compare):
            left=self.expr(node.left,env)
            for op,right_node in zip(node.ops,node.comparators):
                right=self.expr(right_node,env)
                if not _cmp(op,left,right):return False
                left=right
            return True
        if isinstance(node,ast.IfExp):return self.expr(node.body if self.expr(node.test,env) else node.orelse,env)
        if isinstance(node,ast.Subscript):
            data=self.expr(node.value,env)
            if isinstance(node.slice,ast.Slice):
                if type(data) not in (str,list,tuple):raise Unsupported("slice requires sequence")
                bits=[_integer(self.expr(v,env)) if v is not None else None for v in (node.slice.lower,node.slice.upper,node.slice.step)]
                return _value(data[slice(*bits)])
            key=self.expr(node.slice,env)
            if type(data) is dict:
                if type(key) is not str:raise Unsupported("dictionary string key required")
            elif type(data) in (str,list,tuple):_integer(key)
            else:raise Unsupported("subscript only for primitive sequences/dictionaries")
            return _value(data[key])
        if isinstance(node,ast.Call):return self.call(node.func.id,[self.expr(v,env) for v in node.args])
        raise Unsupported("unsupported expression")
    def builtin(self,name,a):
        n=len(a)
        def need(lo,hi=None):
            if not lo<=n<=(lo if hi is None else hi):raise Unsupported("unsupported builtin argument count")
        if name=="len":
            need(1);return len(_sequence(a[0]))
        if name=="abs":
            need(1);return abs(_number(a[0]))
        if name=="round":
            need(1,2);v=_number(a[0])
            digits=_integer(a[1]) if n==2 else None
            if digits is not None and abs(digits)>16:raise BudgetExceeded("round precision limit")
            return round(v) if digits is None else round(v,digits)
        if name=="pow":
            need(2);return _bin(ast.Pow(),a[0],a[1])
        if name=="range":
            need(1,3);r=range(*[_integer(v) for v in a])
            try:count=len(r)
            except OverflowError:raise BudgetExceeded("range length limit")
            if count>MAX_COLLECTION:raise BudgetExceeded("range length limit")
            self.tick(count);return list(r)
        if name=="enumerate":
            need(1,2);seq=_sequence(a[0]);start=_integer(a[1]) if n==2 else 0
            self.tick(len(seq));return list(enumerate(seq,start))
        if name=="zip":
            need(1,MAX_ARGS);seq=[_sequence(v) for v in a];self.tick(min(map(len,seq)))
            return list(zip(*seq))
        if name in ("len","sum","min","max","sorted","reversed","all","any"):
            if name in ("min","max"):
                need(1,MAX_ARGS);seq=_sequence(a[0]) if n==1 else a
                self.tick(len(seq))
                if not seq:raise ValueError("empty sequence")
                if not (all(type(x) in (int,float) for x in seq) or all(type(x) is str for x in seq)):
                    raise Unsupported("min/max only numbers or strings")
                return min(seq) if name=="min" else max(seq)
            if name=="sum":
                need(1,2);seq=_sequence(a[0]);value=_number(a[1]) if n==2 else 0
                for x in seq:self.tick();value=_bin(ast.Add(),value,_number(x))
                return value
            need(1);seq=_sequence(a[0]);self.tick(len(seq))
            if name=="sorted":
                if not (all(type(x) in (int,float) for x in seq) or all(type(x) is str for x in seq)):
                    raise Unsupported("sort only numbers or strings")
                return sorted(seq)
            if name=="reversed":return list(reversed(seq))
            if name=="all":return all(seq)
            if name=="any":return any(seq)
        if name in ("list","tuple"):
            need(0,1);seq=_sequence(a[0]) if n else ()
            self.tick(len(seq));return list(seq) if name=="list" else tuple(seq)
        if name=="bool":
            need(0,1);return bool(a[0]) if n else False
        if name=="str":
            need(0,1)
            if not n:return ""
            if a[0] is None or type(a[0]) in (bool,int,float,str):return str(a[0])
            raise Unsupported("string conversion only for scalar values")
        if name in ("int","float"):
            need(0,1)
            if not n:return 0 if name=="int" else 0.0
            value=a[0]
            if type(value) not in (bool,int,float,str):raise Unsupported("numeric conversion only for scalar")
            if type(value) is str and len(value)>128:raise BudgetExceeded("numeric conversion input limit")
            return int(value) if name=="int" else float(value)
        raise Unsupported("builtin unsupported")


def _json_unique(raw):
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError("duplicate JSON key")
            result[k]=v
        return result
    def constant(_):raise ValueError("nonstandard JSON constant")
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=constant)


def _normal_cases(cases):
    if type(cases) is not list or not 1<=len(cases)<=MAX_CASES:
        raise ValueError("provide 1 to "+str(MAX_CASES)+" explicit input/expected cases")
    result=[]
    for i,case in enumerate(cases,1):
        if type(case) is not dict or any(type(k) is not str for k in case) or not {"function","args","expected"}<=set(case)<={"function","args","expected","name"}:
            raise ValueError("each case must contain function, args, expected; optional name")
        name=case.get("name","case "+str(i))
        if type(name) is not str or not name.strip() or len(name)>120:raise ValueError("invalid case name")
        function=_name(case["function"]);args=case["args"]
        if type(args) is not list or len(args)>MAX_ARGS:raise ValueError("invalid case args")
        _value(args);expected=_value(case["expected"])
        result.append({"name":name,"function":function,"args":args,"expected":expected})
    return result


def parse_cases(raw):
    """User-provided JSON literal cases, never infer or manufacture expected values."""
    if type(raw) is not str or len(raw)>MAX_CASE_JSON:raise ValueError("case JSON size limit")
    try:value=_json_unique(raw)
    except (RecursionError,MemoryError) as exc:raise ValueError("case JSON nesting/size limit") from exc
    if type(value) is dict and set(value)=={"cases"}:value=value["cases"]
    return _normal_cases(value)


def parse_assert_cases(source):
    """Optional independent direct assertions: assert func(literals) == literal."""
    tree,_=_parse(source);cases=[]
    for statement in tree.body:
        if not isinstance(statement,ast.Assert) or statement.msg is not None:
            raise Unsupported("only direct equality assertions are supported")
        expr=statement.test
        if not isinstance(expr,ast.Compare) or len(expr.ops)!=1 or not isinstance(expr.ops[0],ast.Eq) or not isinstance(expr.left,ast.Call):
            raise Unsupported("expected assert function(literals) == literal")
        call=expr.left
        if not isinstance(call.func,ast.Name) or call.keywords:
            raise Unsupported("direct named positional function call required")
        cases.append({"function":_name(call.func.id),"args":[_literal(x) for x in call.args],"expected":_literal(expr.comparators[0])})
    return _normal_cases(cases)


def _externalize(value):
    _value(value)
    if type(value) in (tuple,list):return [_externalize(item) for item in value]
    if type(value) is dict:return {key:_externalize(item) for key,item in value.items()}
    return value


def _equal(a,b):
    if type(a) is bool or type(b) is bool:return type(a) is type(b) and a==b
    if type(a) is list and type(b) is list:return len(a)==len(b) and all(_equal(x,y) for x,y in zip(a,b))
    if type(a) is dict and type(b) is dict:return a.keys()==b.keys() and all(_equal(a[k],b[k]) for k in a)
    return a==b


def run_cases(source,cases,*,origin="user",progress=lambda _:None,cancelled=lambda:False):
    """Actually interpret pure functions and return case-by-case real output."""
    if origin not in ("user","model"):raise ValueError("test origin must be user or model")
    checked=_normal_cases(cases);results=[]
    try:program=Program(source);unsupported=None
    except (Unsupported,ValueError,RecursionError,MemoryError) as exc:program=None;unsupported=str(exc)
    for case in checked:
        item={"name":case["name"],"function":case["function"],
              "expected":_externalize(case["expected"]),"actual":None}
        if cancelled():item.update(status="unsupported",message="cancelled before test")
        elif unsupported:item.update(status="unsupported",message=unsupported)
        elif case["function"] not in program.functions:item.update(status="unsupported",message="test target must be defined in provided source")
        else:
            progress("Testing pure function: "+case["function"])
            runtime=Runtime(program,cancelled)
            try:
                actual=_externalize(runtime.call(case["function"],case["args"]))
                passed=_equal(actual,item["expected"])
                item.update(actual=actual,status="passed" if passed else "failed",
                            message="actual output matched" if passed else "actual output differed",
                            steps=runtime.steps)
            except Unsupported as exc:item.update(status="unsupported",message=str(exc),steps=runtime.steps)
            except (ArithmeticError,ValueError,TypeError,IndexError,KeyError,RecursionError,MemoryError) as exc:
                item.update(status="error",message=type(exc).__name__,steps=runtime.steps)
        results.append(item)
    counts={status:sum(i["status"]==status for i in results) for status in ("passed","failed","unsupported","error")}
    all_passed=counts["passed"]==len(checked)
    explanation="Bounded AST pure-function tests only; no project code executed by CPython."
    if origin=="model":explanation+=" Model-generated expectations are not independent functional verification."
    return {"verified":origin=="user" and all_passed,"all_passed":all_passed,"origin":origin,
            "results":results,"counts":counts,"message":explanation}
