"""VersionPulse: isolated observations, guarded comparisons, local storage."""
import csv
import ctypes as ct
import io
import os
import re
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from statistics import median, quantiles

import psutil

LEGACY_FIELDS = 'id timestamp device app version task mode power seconds cpu_pct rss_mib'.split()
FIELDS = LEGACY_FIELDS + ['task_ms']
KEY = 'device app task mode power seconds'.split()
LIMIT = 5000


def utc():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def duration(value):
    """Optional user timing. A missing duration is never processed as zero."""
    if value is None or (isinstance(value,str) and not value.strip()):
        return None
    try:
        ms = float(value)
    except (TypeError,ValueError,OverflowError):
        ms = -1
    if isinstance(value,bool) or not 0.001 <= ms <= 86400000:
        raise ValueError('任务耗时可留空，或填入 0.001 到 86400000 之间的毫秒数')
    return round(ms,3)


def validate(row):
    if set(row) not in (set(FIELDS),set(LEGACY_FIELDS)):
        raise ValueError('列与模板不一致')
    row = row.copy()
    if not re.fullmatch('[a-f0-9]{32}', row['id']):
        raise ValueError('记录 ID 应为 32 位小写十六进制数')
    stamp = datetime.fromisoformat(row['timestamp'])
    if not stamp.tzinfo:
        raise ValueError('时间需要时区')
    row['timestamp'] = stamp.astimezone(timezone.utc).isoformat(timespec='milliseconds')
    for key in KEY[:-1] + ['version']:
        value = row[key].strip()
        if not re.fullmatch(r'[\w\u4e00-\u9fff][\w .()（）·+#_-]{0,79}', value):
            raise ValueError(key + ' 需以文字、数字或下划线开头，最多 80 字，勿用路径或特殊符号')
        row[key] = value
    if not str(row['version']).strip('0. '):
        raise ValueError('没有可用版本信息，请手动填写版本号')
    if row['mode'] not in ('冷启动后', '暖启动后', '运行中') or row['power'] not in ('接电','电池','未知'):
        raise ValueError('启动模式或供电类型不正确')
    if str(row['seconds']) not in ('5','15','30','60','120'):
        raise ValueError('采样窗口不正确')
    row['seconds'] = int(row['seconds'])
    row['task_ms'] = duration(row.get('task_ms'))
    for k, maximum in [('cpu_pct',100), ('rss_mib',1e9)]:
        v = float(row[k])
        if not 0 <= v <= maximum:
            raise ValueError(k + ' 超出范围')
        row[k] = round(v, 4)
    return row


def decode(text):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')), strict=True)
    if reader.fieldnames not in (FIELDS,LEGACY_FIELDS):
        raise ValueError('请使用导出的 CSV 列名与顺序')
    result = []
    for n, item in enumerate(reader, 2):
        try:
            result.append(validate(item))
        except (ValueError, TypeError, AttributeError, OverflowError):
            raise ValueError(f'第 {n} 行格式异常，未导入任何记录') from None
        if n > LIMIT + 1:
            raise ValueError('一次最多导入 5000 行')
    if not result:
        raise ValueError('没有数据行')
    return result


def encode(rows):
    output = io.StringIO()
    writer = csv.DictWriter(output, FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.execute('CREATE TABLE IF NOT EXISTS machine(code TEXT)')
            if not self.db.execute('SELECT code FROM machine').fetchone():
                self.db.execute('INSERT INTO machine VALUES (?)', ('PC-'+secrets.token_hex(5),))
            self.device = self.db.execute('SELECT code FROM machine').fetchone()[0]
            self.db.execute('CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, timestamp TEXT, device TEXT, app TEXT, version TEXT, task TEXT, mode TEXT, power TEXT, seconds INTEGER, cpu_pct REAL, rss_mib REAL, task_ms REAL)')
            if 'task_ms' not in {r['name'] for r in self.db.execute('PRAGMA table_info(records)')}:
                self.db.execute('ALTER TABLE records ADD COLUMN task_ms REAL')

    def add(self, items):
        n = 0
        with self.db:
            for item in items:
                row = validate(item)
                found = self.db.execute('SELECT * FROM records WHERE id=?', (row['id'],)).fetchone()
                if found:
                    if dict(found) != row:
                        raise ValueError('存在相同 ID、不同内容的记录；整批已撤回')
                    continue
                self.db.execute('INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', [row[k] for k in FIELDS])
                n += 1
            if self.db.execute('SELECT COUNT(*) FROM records').fetchone()[0] > LIMIT:
                raise ValueError('历史上限为 5000 条，请先导出并清理')
        return n

    def rows(self):
        return [dict(x) for x in self.db.execute('SELECT * FROM records ORDER BY timestamp DESC')]

    def delete(self, record_id):
        with self.db:
            self.db.execute('DELETE FROM records WHERE id=?', (record_id,))

    def set_duration(self, record_id, value):
        with self.db:
            updated = self.db.execute('UPDATE records SET task_ms=? WHERE id=?', (duration(value),record_id))
            if not updated.rowcount:
                raise ValueError('记录已不存在，刷新后重试')


def compare(rows, sample_id, a, b):
    ref = next((x for x in rows if x['id'] == sample_id), None)
    if not ref or not a or not b or a == b:
        raise ValueError('请选择两个不同版本')
    def matches(x):
        return all(ref[k] == x[k] for k in KEY)
    groups = [[x for x in rows if matches(x) and x['version'] == ver] for ver in (a,b)]
    if not all(groups):
        raise ValueError('没有相同条件下的记录')
    if ref['power'] == '未知':
        raise ValueError('供电条件未知，仅保留原始记录')
    result = dict(counts=list(map(len, groups)), excluded=len(rows)-sum(map(len, groups)))
    for k in ('cpu_pct','rss_mib','task_ms'):
        pair = []
        for group in groups:
            vals = [r[k] for r in group if r.get(k) is not None]
            if not vals:
                pair.append(dict(values=[],low=None,mid=None,high=None))
                continue
            q = quantiles(vals, n=4, method='inclusive') if len(vals)>1 else vals*3
            pair.append(dict(values=vals, low=q[0], mid=median(vals), high=q[2]))
        x,y = pair
        label = '样本不足'
        counts = [len(g['values']) for g in pair]
        if max(counts) == 0:
            label = '未填写'
        elif min(counts) >= 5:
            label = ('中间区间重叠' if max(x['low'],y['low']) <= min(x['high'],y['high'])
                     else ('观察值较高' if y['mid'] > x['mid'] else '观察值较低'))
        result[k] = dict(pair=pair, counts=counts, label=label, delta=(y['mid']-x['mid'] if min(counts) else None))
    return result


def file_version(file):
    """Read Windows fixed file version when available; do not load the executable."""
    if os.name != 'nt' or not file:
        return ''
    lib = ct.windll.version
    length = lib.GetFileVersionInfoSizeW(file, None)
    if not 0 < length < 16*1024*1024:
        return ''
    data = ct.create_string_buffer(length)
    if not lib.GetFileVersionInfoW(file, 0, length, data):
        return ''
    ptr = ct.POINTER(ct.c_uint32)()
    size = ct.c_uint()
    if not lib.VerQueryValueW(data, '\\', ct.byref(ptr), ct.byref(size)) or size.value < 16:
        return ''
    if not (ptr[2] or ptr[3]):
        return ''
    return f'{ptr[2]>>16}.{ptr[2]&65535}.{ptr[3]>>16}.{ptr[3]&65535}'


def power():
    b = psutil.sensors_battery()
    return '未知' if b is None or b.power_plugged is None else ('接电' if b.power_plugged else '电池')


def inspect_pid(pid):
    if not isinstance(pid,int) or not 0 < pid <= 2147483647:
        raise ValueError('请输入任务管理器中的 PID')
    p = psutil.Process(pid)
    return dict(app=p.name(), version=file_version(p.exe()), power=power(), created=p.create_time())


def observe(pid, fields, device, stop):
    p = psutil.Process(pid)
    if not p.is_running() or p.create_time() != fields['created'] or p.name() != fields['app']:
        raise ValueError('进程已经变更，请重新读取')
    original = inspect_pid(pid)
    if original['version'] and original['version'] != fields['version']:
        raise ValueError('文件版本已变，请重新读取')
    row = validate({k:fields[k] for k in ['app','version','task','mode','power','seconds']} |
                   dict(id=uuid.uuid4().hex,timestamp=utc(),device=device,cpu_pct=0,rss_mib=0,
                        task_ms=fields.get('task_ms')))
    if row['power'] == '未知':
        raise ValueError('请确认供电状态')
    if original['power'] not in ('未知',row['power']):
        raise ValueError('供电已变化，请重新读取')
    def cpu():
        t = p.cpu_times()
        return t.system + t.user
    base = cpu()
    start = time.monotonic()
    memory = []
    for tick in range(1,row['seconds']+1):
        if stop.wait(max(0, start+tick-time.monotonic())):
            raise ValueError('已取消采样')
        if not p.is_running() or power() != original['power'] or abs(time.monotonic()-start-tick)>0.65:
            raise ValueError('进程结束、供电变化或采样延迟，请重新采样')
        memory.append(p.memory_info().rss/1048576)
    row['cpu_pct'] = min(100, 100*(cpu()-base)/(time.monotonic()-start)/(psutil.cpu_count() or 1))
    row['rss_mib'] = median(memory)
    if not p.is_running() or inspect_pid(pid) != original:
        raise ValueError('采样期间目标或供电发生变化，记录已丢弃')
    return validate(row)
