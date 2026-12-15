"""Logged-in infrastructure owner runs these commands locally, never in Telegram."""
import argparse
import sqlite3
from pathlib import Path
from server import init_database

p=argparse.ArgumentParser(description='BARIOR local administration')
p.add_argument('--db',required=True,type=Path)
sub=p.add_subparsers(dest='cmd',required=True)
s=sub.add_parser('bootstrap-owner')
s.add_argument('--telegram-id',required=True,type=int)
s.add_argument('--name',required=True)
backup=sub.add_parser('backup')
backup.add_argument('destination',type=Path)
a=p.parse_args()
if a.cmd=='bootstrap-owner':
    if not 0<a.telegram_id<2**52 or not a.name.strip():
        p.error('Требуются имя и проверенный числовой Telegram ID владельца.')
    db=init_database(a.db,False)
    db.bootstrap_owner(str(a.telegram_id),a.name.strip())
    print('Владелец добавлен; дальше вход только через подписанные данные Telegram.')
else:
    if not a.db.is_file() or a.destination.exists() or a.db.resolve()==a.destination.resolve():
        p.error('Нужны существующая база и новый отдельный файл для копии.')
    src=sqlite3.connect(a.db)
    dst=sqlite3.connect(a.destination)
    try:
        src.backup(dst)
        if dst.execute('PRAGMA quick_check').fetchone()[0]!='ok':
            raise RuntimeError('Ошибка проверки копии.')
    finally:
        dst.close()
        src.close()
    a.destination.chmod(0o600)
    print('Копия проверена.')
