#!/usr/bin/env python3
"""SSH Linux pre-check evidence from a selectable local command file."""
import argparse
import getpass
import pathlib
import re
import sys
from datetime import datetime, timezone
import paramiko
from PIL import Image, ImageDraw, ImageFont

BASE = pathlib.Path(__file__).resolve().parent
WIDTH, HEIGHT, MARGIN = 1440, 920, 28

def font(size):
    for p in ('C:/Windows/Fonts/consola.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf'):
        if pathlib.Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

def choose_file(value, directory):
    if value:
        p = pathlib.Path(value).expanduser().resolve()
    else:
        files = sorted(directory.glob('*.txt'))
        if not files:
            raise ValueError(f'No .txt command files in {directory}; use --commands PATH')
        print('\nAvailable command files:')
        for i, f in enumerate(files, 1):
            print(f'  {i}. {f.name}')
        while True:
            choice = input('Select file number (or q to quit): ').strip()
            if choice.lower() == 'q':
                raise KeyboardInterrupt
            if choice.isdigit() and 1 <= int(choice) <= len(files):
                p = files[int(choice)-1]
                break
            print('Invalid selection.')
    if not p.is_file():
        raise ValueError(f'Command file not found: {p}')
    return p

def load_commands(path):
    commands = []
    for number, raw in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
        command = raw.strip()
        if not command or command.startswith('#'):
            continue
        commands.append({'line': number, 'command': command})
    if not commands:
        raise ValueError('Command file has no executable lines')
    return commands

def wrap_line(line, draw, f, max_width):
    if not line:
        return ['']
    chunks = []
    while line:
        end = len(line)
        while end > 1 and draw.textbbox((0, 0), line[:end], font=f)[2] > max_width:
            end -= 1
        chunks.append(line[:end]); line = line[end:]
    return chunks

def create_pngs(folder, records, host, user):
    f = font(19)
    image = None
    draw = None
    y = 0
    page = 0
    def new_page():
        nonlocal image, draw, y, page
        if image is not None:
            image.save(folder / f'pre_terminal_{page:02d}.png')
        page += 1
        image = Image.new('RGB', (WIDTH, HEIGHT), '#101820')
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, WIDTH, 56), fill='#273949')
        draw.text((MARGIN, 14), f'LINUX PRE-CHECK | {host} | PAGE {page}', font=font(21), fill='white')
        y = 76
    new_page()
    for record in records:
        parts = [(f'[{user}@{host} ~]$ {record["command"]}', '#79d4ff')]
        parts += [(line, '#d5e3ed') for line in (record['stdout'] or '(no stdout)').splitlines()]
        parts += [(f'[stderr] {line}', '#ffcf82') for line in record['stderr'].splitlines()]
        parts += [(f'[exit code {record["exit_code"]}]', '#8dd8a8'), ('', '#d5e3ed')]
        for text, color in parts:
            for segment in wrap_line(text.expandtabs(4), draw, f, WIDTH - 2*MARGIN):
                if y + 26 > HEIGHT - 25:
                    new_page()
                draw.text((MARGIN, y), segment, font=f, fill=color)
                y += 23
    image.save(folder / f'pre_terminal_{page:02d}.png')
    return page

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True, help='Linux host IP or DNS')
    parser.add_argument('--user', required=True, help='SSH username')
    parser.add_argument('--port', type=int, default=22)
    parser.add_argument('--commands', help='Local command file path; otherwise select from menu')
    parser.add_argument('--command-dir', default=str(BASE), help='Folder searched for .txt command files')
    parser.add_argument('--output-dir', default=str(BASE / 'precheck_evidence'))
    parser.add_argument('--known-hosts', help='Verified OpenSSH known_hosts file')
    parser.add_argument('--timeout', type=int, default=60, help='Per-command timeout in seconds')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.timeout < 1:
        parser.error('Invalid port or timeout')
    try:
        selected = choose_file(args.commands, pathlib.Path(args.command_dir).expanduser().resolve())
        commands = load_commands(selected)
        print(f'Using {selected} ({len(commands)} commands)')
        print('Only run command files you trust. Commands execute on the remote Linux host.')
        password = getpass.getpass('SSH password (not saved): ')
        client = paramiko.SSHClient()
        if args.known_hosts:
            client.load_host_keys(args.known_hosts)
        else:
            client.load_system_host_keys()
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        records = []
        try:
            client.connect(args.host, port=args.port, username=args.user, password=password,
                           allow_agent=False, look_for_keys=False, timeout=15, auth_timeout=15)
            for item in commands:
                command = item['command']
                print(f'Running line {item["line"]}: {command}')
                stdin, stdout, stderr = client.exec_command(command, timeout=args.timeout)
                stdin.close()
                # Channel timeout applies to reads as well as command setup.
                stdout.channel.settimeout(args.timeout)
                out = stdout.read().decode('utf-8', 'replace').rstrip()
                err = stderr.read().decode('utf-8', 'replace').rstrip()
                code = stdout.channel.recv_exit_status()
                records.append({**item, 'stdout': out, 'stderr': err, 'exit_code': code})
        finally:
            client.close()
            del password
        safehost = re.sub(r'[^A-Za-z0-9_.-]', '_', args.host)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        folder = pathlib.Path(args.output_dir).expanduser().resolve() / safehost / stamp
        folder.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc).isoformat()
        lines = [f'LINUX PRE-CHECK | {args.host} | {now}', 'Terminal-style output (not a live PuTTY capture).', '']
        for r in records:
            lines.extend([f'[{args.user}@{args.host} ~]$ {r["command"]}', r['stdout'] or '(no stdout)'])
            if r['stderr']:
                lines.append('[stderr] ' + r['stderr'])
            lines.extend([f'[exit code {r["exit_code"]}]', ''])
        (folder / 'pre_terminal.txt').write_text('\n'.join(lines), encoding='utf-8')
        count = create_pngs(folder, records, args.host, args.user)
        print(f'Completed: {folder}\nSaved pre_terminal.txt and {count} PNG(s).')
        return 0
    except (ValueError, OSError, EOFError, KeyboardInterrupt, paramiko.SSHException, TimeoutError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1

if __name__ == '__main__':
    sys.exit(main())
