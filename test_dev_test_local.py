import json
import unittest
from unittest.mock import patch
import dev_test_local as d


def test_case(name,args,expected):
    return {"function":name,"args":args,"expected":expected}


class PureTestTests(unittest.TestCase):
    def test_real_math_outputs_and_mismatch(self):
        source="def add(a,b):\\n    return a+b\\n".replace(chr(92)+"n",chr(10))
        result=d.run_cases(source,[test_case("add",[10,20],30),test_case("add",[2,3],6)])
        self.assertFalse(result["verified"])
        self.assertEqual(result["counts"],{"passed":1,"failed":1,"unsupported":0,"error":0})
        self.assertEqual([i["actual"] for i in result["results"]],[30,5])
    def test_real_function_loops_and_strings(self):
        source="""
def analyze(xs, prefix="abc"):
    total = 0
    out = []
    for i,x in enumerate(xs):
        if x > 2:
            total += x
            out += [i]
    count = 0
    while count < 3:
        count += 1
    return {"sum": total, "indices": out, "text": prefix[::-1], "count": count}
"""
        case=test_case("analyze",[[1,7,3,0]],{"sum":10,"indices":[1,2],"text":"cba","count":3})
        result=d.run_cases(source,[case])
        self.assertTrue(result["verified"],result)
    def test_recursive_function_and_default_positional(self):
        source="""
FACTOR = 2
def fact(n: int) -> int:
    if n <= 1:
        return 1
    return n*fact(n-1)
def transformed(n, extra=1):
    return fact(n)*FACTOR + extra
"""
        result=d.run_cases(source,[test_case("transformed",[5],241)])
        self.assertTrue(result["verified"],result)
    def test_safe_builtin_and_tuple_return(self):
        source="""
def stats(values):
    x,y = values[0], values[1]
    ordered = sorted(values)
    return (len(values), min(values), max(values), sum(values), ordered, abs(x-y))
"""
        result=d.run_cases(source,[test_case("stats",[[5,1,3]],[3,1,5,9,[1,3,5],4])])
        self.assertTrue(result["verified"],result)
    def test_model_expectations_not_independent(self):
        result=d.run_cases("def f(x): return x", [test_case("f",[True],True)],origin="model")
        self.assertTrue(result["all_passed"]);self.assertFalse(result["verified"])
        self.assertIn("not independent",result["message"])
    def test_bool_is_not_numeric_expected(self):
        result=d.run_cases("def f(x): return x", [test_case("f",[True],1)])
        self.assertFalse(result["verified"]);self.assertEqual(result["counts"]["failed"],1)
    def test_case_must_name_actual_source_function(self):
        result=d.run_cases("def f(x): return x",[test_case("len",[[1,2]],2)])
        self.assertEqual(result["counts"]["unsupported"],1)
    def test_no_external_apis_or_python_exec(self):
        # Pin critical host escape functions to fail if the interpreter ever uses them.
        with patch("builtins.open",side_effect=AssertionError("file access")),patch("builtins.exec",side_effect=AssertionError("exec")),patch("builtins.eval",side_effect=AssertionError("eval")):
            result=d.run_cases("def f(x): return x*x",[test_case("f",[9],81)])
        self.assertTrue(result["verified"],result)
        for source in (
            "import os\\ndef f(x): return 1",
            "def f(x): return open('E:/zd/should-not-create.txt','w')",
            "def f(x): return __import__('os').system('echo 1')",
            "def f(x): return ().__class__",
            "def f(x): return getattr(x,'__class__')",
            "def f(x): return eval('2+2')",
            "def f(x): return [y for y in x]",
            "def f(x): return (lambda y:y)(x)",
            "def f(x):\\n    if False: import socket\\n    return x",
            "def f(x):\\n    x[0]=2\\n    return x",
            "@print\\ndef f(x): return x",
            "class X: pass\\ndef f(x): return x",
            "def f(x):\\n    global y\\n    y=1\\n    return x",
            "def f(x):\\n    def hidden(): return x\\n    return hidden()",
        ):
            with self.subTest(source=source):
                source=source.replace(chr(92)+"n",chr(10))
                result=d.run_cases(source,[test_case("f",[1],1)])
                self.assertFalse(result["verified"])
                self.assertEqual(result["counts"]["unsupported"],1,result)
    def test_dos_bounds(self):
        for source in (
            "def f(x): return 2**1000000",
            "def f(x): return 'aa'*10000000",
            "def f(x): return list(range(10000000))",
            "def f(x): return x**x",
            "def f(x): return f(x)",
            "def f(x):\\n    while True: pass",
            "def f(x): return [x]*10000000",
        ):
            with self.subTest(source=source):
                result=d.run_cases(source.replace(chr(92)+"n",chr(10)),[test_case("f",[128],0)])
                self.assertFalse(result["verified"])
                self.assertEqual(result["counts"]["unsupported"],1,result)
    def test_reject_invalid_inputs_and_huge_literals(self):
        for value in (10**500, float("inf"), "x"*5000, list(range(1000))):
            with self.assertRaises((d.Unsupported,ValueError)):
                d.run_cases("def f(x): return 1",[test_case("f",[value],1)])
        with self.assertRaises(ValueError):d.parse_cases('[{"function":"f","args":[1],"expected":1,"expected":2}]')
        with self.assertRaises(ValueError):d.parse_cases('[{"function":"f","args":[1],"expected":NaN}]')
        with self.assertRaises(ValueError):d.parse_cases('[{"function":"f","args":[1]}]')
    def test_runtime_error_not_passed(self):
        result=d.run_cases("def ratio(a,b): return a/b",[test_case("ratio",[2,0],0)])
        self.assertEqual(result["counts"]["error"],1)
        self.assertEqual(result["results"][0]["message"],"ZeroDivisionError")
    def test_user_direct_assertions_only(self):
        cases=d.parse_assert_cases("assert mix([1,2], 3) == [1,2,3]\\nassert mix([], 7) == [7]".replace(chr(92)+"n",chr(10)))
        result=d.run_cases("def mix(a,b): return a+[b]",cases)
        self.assertTrue(result["verified"],result)
        for source in ("import unittest", "assert open('a') == 'x'", "assert f(1) == __import__('os')",
                       "assert f(x) == 1", "assert f(1) > 0"):
            # Direct named calls with unknown target names are parsed; the
            # interpreter later rejects them unless in actual source.
            if source.startswith("assert open"):
                out=d.run_cases("def f(x): return x",d.parse_assert_cases(source))
                self.assertFalse(out["verified"]);continue
            with self.assertRaises(d.Unsupported):d.parse_assert_cases(source)
    def test_cancelled_loop_stops_before_budget(self):
        counter=[0]
        def cancel():
            counter[0]+=1
            return counter[0]>=3
        source="def f(x):\\n    while True: pass".replace(chr(92)+"n",chr(10))
        result=d.run_cases(source,[test_case("f",[1],1)],cancelled=cancel)
        item=result["results"][0]
        self.assertEqual(item["status"],"unsupported")
        self.assertIn("cancelled",item["message"])
        self.assertLess(item["steps"],d.MAX_STEPS)


if __name__=="__main__":unittest.main()
