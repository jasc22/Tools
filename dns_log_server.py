#!/usr/bin/env python3
"""
Minimal authoritative DNS server that logs every query name for a zone you
control - lab / authorized testing only.

    pip install dnslib
    sudo python3 dns_log_server.py --zone ex.lab.example.com --log dns_queries.log

Delegate the zone to this host first (registrar / parent zone):

    ex.lab.example.com.  IN NS  ns1.example.com.
    ns1.example.com.     IN A   <this host's IP>

Then run Invoke-DnsExfilTest.ps1 with -Domain ex.lab.example.com, and
reassemble offline:

    python3 reassemble.py -f dns_queries.log -o out

Notes:
  - Answers in-zone A queries with 127.0.0.1 (TTL 0); other record types get
    NXDOMAIN; out-of-zone queries get REFUSED.
  - This is NOT a recursive resolver. Keep it firewalled to your lab network
    so you do not run an open resolver.
  - Quick local test without delegation or root:
        python3 dns_log_server.py --zone ex.lab.example.com --port 5353
    then point the client straight at it (-DnsServer <ip>).
"""
import argparse
from dnslib import RR, QTYPE, A, RCODE
from dnslib.server import DNSServer, BaseResolver


class LoggingResolver(BaseResolver):
    def __init__(self, zone, logpath):
        self.zone = zone.lower().rstrip('.') + '.'
        self.log = open(logpath, 'a', buffering=1)

    def resolve(self, request, handler):
        reply = request.reply()
        qname = str(request.q.qname)            # includes trailing dot

        if not qname.lower().endswith(self.zone):
            reply.header.rcode = RCODE.REFUSED  # not authoritative here
            return reply

        self.log.write(qname.rstrip('.') + '\n')

        if QTYPE[request.q.qtype] == 'A':
            reply.add_answer(RR(qname, QTYPE.A, rdata=A('127.0.0.1'), ttl=0))
        else:
            reply.header.rcode = RCODE.NXDOMAIN
        return reply


def main():
    ap = argparse.ArgumentParser(
        description='Authoritative DNS query logger for exfil testing (lab use).')
    ap.add_argument('--zone', required=True,
                    help='zone you delegated, e.g. ex.lab.example.com')
    ap.add_argument('--listen', default='0.0.0.0', help='listen address (default 0.0.0.0)')
    ap.add_argument('--port', type=int, default=53)
    ap.add_argument('--log', default='dns_queries.log',
                    help='query log file, one FQDN per line')
    args = ap.parse_args()

    resolver = LoggingResolver(args.zone, args.log)
    server = DNSServer(resolver, port=args.port, address=args.listen)
    print(f"logging *.{args.zone} on {args.listen}:{args.port} -> {args.log} (Ctrl+C to stop)")
    try:
        server.start()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
