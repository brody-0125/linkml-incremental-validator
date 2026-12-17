"""Compare official JSON Schema validation and candidate validation independently."""
import json,os
from pathlib import Path
from copy import deepcopy
from linkml.validator import Validator
from linkml.validator.plugins import JsonschemaValidationPlugin
from linkml_incremental_validator import IncrementalValidationPlugin,read,compile_schema,Session
os.chdir(Path(__file__).resolve().parents[1]/'examples')
out=[]
for schema,cases in [('commerce',[]),('native',[])]:
 path=schema+'.yaml'
 reference=Validator(path,validation_plugins=[JsonschemaValidationPlugin(closed=True)])
 candidate=Validator(path,validation_plugins=[IncrementalValidationPlugin()])
 if schema=='commerce':
    original=read('sample.json')
    for cls,field,values in [('Product','floor_price',[0,1,1.,-1,'4',False,None,1.2]),('Product','active',[0,'false',False,None]),('Store','region',[2,'',True,None]),('OrderLine','note',[None,True,'ok',[],{}]),('OrderLine','price',[0,-1,1.,True,'0',None]),('Warehouse','products',[[],['A'],['Z'],None]),('OrderLine','substitute',[None,'A','missing']),('Store','warehouse',['W1','missing']),('OrderLine','product',['A','B'])]:
        for x in values:
            doc=deepcopy(original);doc[cls][0][field]=x
            cases.append((f'{cls}.{field}',x,doc))
    for cls,rows in original.items():
        for field in list(rows[0])+['extra']:
            doc=deepcopy(original)
            if field=='extra':doc[cls][0]['extra']=1
            else:del doc[cls][0][field]
            cases.append((f'{cls}.{field}','absent/extra',doc))
 else:
    for kind in ['paid','new']:
        for value in ['absent',None,'R1','',5]:
            row=dict(id='1',kind=kind,shop='S',code='A')
            if value!='absent':row['receipt']=value
            cases.append(('native.'+kind,value,dict(purchases=[row])))
    row=dict(id='A',kind='new',shop='S',code='B')
    cases.append(('native.unique','duplicate',dict(purchases=[row,dict(row,id='B')])))
 for name,x,doc in cases:
    a=reference.validate(doc,'Snapshot').results
    b=candidate.validate(doc,'Snapshot').results
    category='match' if bool(a)==bool(b) else ('extra constraint' if b and all(e.type in ('REFERENCE','NATIVE-0002') for e in b) else 'semantic difference')
    out.append(dict(case=name,value=x,official=[e.message for e in a],candidate=[e.type for e in b],category=category))
print(json.dumps(out,ensure_ascii=False,indent=2))
expected = [
    ("Warehouse.products", ["Z"], ["REFERENCE"]),
    ("OrderLine.substitute", "missing", ["REFERENCE"]),
    ("Store.warehouse", "missing", ["REFERENCE"]),
    ("native.unique", "duplicate", ["NATIVE-0002"]),
]
actual = [(r["case"], r["value"], r["candidate"]) for r in out if r["category"] != "match"]
assert len(out) == 70 and actual == expected, actual
