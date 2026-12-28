import unittest
from unittest.mock import Mock
from decimal import Decimal
import calculator_local as c
class CalculatorTests(unittest.TestCase):
    def test_exact_plan_and_actual_result(self):
        plan=c.compile_request("计算25乘36")
        self.assertEqual(plan.buttons,("num2Button","num5Button","multiplyButton","num3Button","num6Button","equalButton"))
        self.assertIsNone(c.compile_request("计算(1+2)*3"))
        seen=[]
        def observe():
            display={"source":"uia","role":"Text","automation_id":"CalculatorResults","text":"显示为 "+("900" if seen and seen[-1]=="equalButton" else "0"),"rect":[0,0,10,10]}
            ids=("clearButton",)+plan.buttons
            return [display]+[{"source":"uia","role":"Button","automation_id":x,"text":x,"invokable":True,"runtime_id":[i+1],"rect":[i*10,20,i*10+8,28]} for i,x in enumerate(ids)]
        result=c.run(plan,observe,lambda t:seen.append(t["automation_id"]),lambda:True)
        self.assertEqual(result,Decimal(900));self.assertEqual(seen,["clearButton",*plan.buttons])
    def test_no_replay_or_invented_success(self):
        plan=c.compile_request("计算25乘36")
        invoke=Mock()
        with self.assertRaises(RuntimeError):c.run(plan,lambda:[],invoke,lambda:True)
        invoke.assert_not_called()
        self.assertIsNone(c.display([{"source":"ocr","text":"900","automation_id":"CalculatorResults"}]))
if __name__=="__main__":unittest.main()
