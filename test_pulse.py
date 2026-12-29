import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from app import Session
from pulse import Store, compare, decode, encode, validate, inspect_pid, observe, power, duration, LEGACY_FIELDS

EXAMPLE = Path(__file__).with_name('example.csv').read_text(encoding='utf-8-sig')


class Comparison(unittest.TestCase):
    def setUp(self):
        self.rows = decode(EXAMPLE)
        self.a = self.rows[0]
        self.b = self.rows[7]
        self.args = self.a['id'], self.a['version'], self.b['version']

    def test_quartiles_and_exclusions(self):
        result = compare(self.rows, *self.args)
        self.assertEqual(result['counts'], [7, 7])
        self.assertEqual(result['excluded'], 1)
        self.assertEqual(result['cpu_pct']['label'], '中间区间重叠')
        self.assertEqual(result['rss_mib']['delta'], 115)
        self.assertEqual(result['rss_mib']['label'], '观察值较高')
        self.assertEqual(result['rss_mib']['pair'][0]['low'], 362.5)

    def test_small_groups(self):
        result = compare([self.a, self.b], *self.args)
        self.assertEqual(result['rss_mib']['label'], '样本不足')

    def test_duration_is_independent(self):
        timing=compare(self.rows,*self.args)['task_ms']
        self.assertEqual(timing['counts'],[6,7])
        self.assertEqual(timing['delta'],152.5)
        self.assertEqual(timing['pair'][0]['low'],923.75)
        self.assertEqual(timing['pair'][1]['high'],1125)
        self.assertEqual(timing['label'],'观察值较高')
        for n in (5,4,0):
            rows=[r|dict(task_ms=None) if i<n or i>=7 else r for i,r in enumerate(self.rows)]
            result=compare(rows,*self.args)
            self.assertIsNone(result['task_ms']['delta'])
            self.assertIsNone(result['task_ms']['pair'][1]['mid'])
            self.assertEqual(result['rss_mib']['delta'],115)
        for n in (4,5):
            rows=[r|dict(task_ms=None) if n<=i<7 else r for i,r in enumerate(self.rows)]
            result=compare(rows,*self.args)
            self.assertEqual(result['task_ms']['label'],'样本不足' if n<5 else '观察值较高')
            self.assertEqual(result['task_ms']['counts'],[n,7])
        for bad in (True,'NaN','-1',0,'Infinity','0.00001','86400001'):
            with self.subTest(value=bad),self.assertRaises(ValueError):
                duration(bad)
        self.assertIsNone(duration(''))
        self.assertIsNone(duration(None))

    def test_legacy_csv_and_database(self):
        old='\n'.join(line.rsplit(',',1)[0] for line in EXAMPLE.splitlines())
        old_rows=decode(old)
        self.assertEqual(compare(old_rows,*self.args)['task_ms']['label'],'未填写')
        self.assertEqual(decode(encode(old_rows)),old_rows)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'legacy.sqlite3'
            db=sqlite3.connect(path)
            db.execute('CREATE TABLE machine(code TEXT)')
            db.execute("INSERT INTO machine VALUES ('PC-legacy')")
            db.execute('CREATE TABLE records(id TEXT PRIMARY KEY,timestamp TEXT,device TEXT,app TEXT,version TEXT,task TEXT,mode TEXT,power TEXT,seconds INTEGER,cpu_pct REAL,rss_mib REAL)')
            db.execute('INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?,?,?)',[self.a[k] for k in LEGACY_FIELDS])
            db.commit()
            db.close()
            for cycle in range(2):
                store=Store(path)
                try:
                    self.assertEqual(store.device,'PC-legacy')
                    self.assertEqual(store.rows(),old_rows[:1])
                    self.assertEqual(store.add(old_rows[:1]),0)
                    store.set_duration(self.a['id'],'12.345')
                    self.assertEqual(store.rows()[0]['task_ms'],12.345)
                    store.set_duration(self.a['id'],'')
                    self.assertEqual(store.rows()[0],old_rows[0])
                finally:
                    store.db.close()

    def test_match_all_dimensions(self):
        for k in ['task','app','device','power','mode','seconds']:
            with self.subTest(field=k), self.assertRaises(ValueError):
                compare([self.a, self.b | {k:'other'}],*self.args)
        with self.assertRaises(ValueError):
            compare([r|dict(power='未知') for r in self.rows],*self.args)
        with self.assertRaises(ValueError):
            compare(self.rows,self.a['id'],self.a['version'],self.a['version'])

    def test_round_trip(self):
        self.assertEqual(decode('\ufeff'+encode(self.rows)),self.rows)
        for bad in [dict(task='=12+3'),dict(device='@cell'),dict(seconds=-5),dict(cpu_pct='NaN'),dict(rss_mib='-1'),dict(timestamp='2025-01-01')]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                validate(self.a|bad)
        with self.assertRaises(ValueError):
            decode(EXAMPLE+',\n')

    def test_import_atomicity(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'test.db')
            try:
                self.assertEqual(store.add([self.a]),1)
                self.assertEqual(store.add([self.a]),0)
                with self.assertRaises(ValueError):
                    store.add([self.b,self.a | dict(task='other')])
                self.assertEqual(store.rows(),[self.a])
                store.delete(self.a['id'])
                self.assertEqual(store.rows(),[])
            finally:
                store.db.close()

    def test_demo_isolation(self):
        with tempfile.TemporaryDirectory() as folder:
            session=Session(Path(folder))
            try:
                self.assertEqual(session.handle('list',{})['rows'],[])
                self.assertEqual(session.handle('list',{'demo':True})['rows'],self.rows)
                with self.assertRaises(ValueError):
                    session.handle('import',{'text':EXAMPLE})
                with self.assertRaises(ValueError):
                    session.handle('start',{})
                self.assertEqual(session.store.rows(),[])
            finally:
                session.store.db.close()


class LocalSampling(unittest.TestCase):
    def test_no_battery(self):
        with patch('pulse.psutil.sensors_battery',return_value=None):
            self.assertEqual(power(),'未知')

    def test_cancel(self):
        pid=os.getpid()
        info=inspect_pid(pid)
        fields=info|dict(task='test',mode='运行中',seconds=5)
        fields['power']='接电' if info['power']=='未知' else info['power']
        fields['version']=info['version'] or '1'
        stop=threading.Event()
        stop.set()
        with self.assertRaisesRegex(ValueError,'取消'):
            observe(pid,fields,'unit',stop)

    def test_real_measurement(self):
        pid=os.getpid()
        info=inspect_pid(pid)
        fields=info|dict(task='test',mode='运行中',seconds=5)
        fields['power']='接电' if info['power']=='未知' else info['power']
        fields['version']=info['version'] or '1'
        row=observe(pid,fields|{'task_ms':'1250.5'},'unit',threading.Event())
        self.assertEqual(row['task_ms'],1250.5)
        self.assertGreater(row['rss_mib'],0)
        self.assertGreaterEqual(row['cpu_pct'],0)
        self.assertNotIn('pid',row)


if __name__=='__main__':
    unittest.main()
