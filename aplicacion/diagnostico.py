"""Interfaz de solo lectura para agentes: python diagnostico.py todo --json."""
import argparse
import json
import sys
import re
from src.market_diagnostics import market_diagnostics
from datetime import datetime, timezone
from src.diagnostics import ROOT, status, web_status, recent_errors, redact, secret_values, cloud_probe


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', nargs='?', default='todo', choices=('todo', 'estado', 'web', 'errores', 'bolsa', 'nube', 'historico'))
    parser.add_argument('--actualizar', action='store_true', help='Descargar y evaluar histórico; guarda reporte local')
    parser.add_argument('--ticker', help='Filtrar diagnóstico bursátil, por ejemplo SOXS')
    parser.add_argument('--port', type=int, default=5050)
    parser.add_argument('--lines', type=int, default=30)
    parser.add_argument('--json', action='store_true', help='JSON compacto para herramientas')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 1 <= args.lines <= 200:
        parser.error('Usa un puerto entre 1 y 65535 y entre 1 y 200 líneas.')
    if args.ticker and not re.fullmatch(r'[A-Za-z0-9.^=-]{1,20}', args.ticker):
        parser.error('Símbolo inválido.')
    result = {'schema_version': '1.1', 'generated_at_utc': datetime.now(timezone.utc).isoformat(), 'read_only': True}
    if args.actualizar and args.command != 'historico':
        parser.error('--actualizar sólo aplica a historico')
    if args.command == 'historico':
        sys.path.insert(0, str(ROOT / 'tools' / 'NOTIFICADOR_BOT'))
        from historical_report import REPORT, refresh_report
        if args.actualizar:
            result['read_only'] = False
            report = refresh_report((args.ticker.upper(),) if args.ticker else ('SPY','AAPL','SOXS'))
        else:
            report = json.loads(REPORT.read_text(encoding='utf-8')) if REPORT.exists() else {'status':'sin_reporte'}
        result['historico'] = report
    if args.command == 'nube':
        result['cloud'] = cloud_probe()
    if args.command in ('todo', 'bolsa'):
        result['bolsa'] = market_diagnostics(ticker=args.ticker)
    if args.command == 'bolsa':
        result['logs'] = recent_errors(lines=args.lines)
    if args.command in ('todo', 'estado'):
        result['status'] = status()
    if args.command in ('todo', 'web'):
        result['web'] = web_status(args.port)
    if args.command in ('todo', 'errores'):
        result['logs'] = recent_errors(lines=args.lines)
    print(redact(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2), secret_values()))


if __name__ == '__main__':
    main()
