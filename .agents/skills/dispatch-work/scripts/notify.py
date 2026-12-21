"""Send one fixed dashboard event from coordinator-owned assignment metadata."""
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from uuid import UUID

STATE = Path("/mnt/user/codex-storage/state")
REGISTRY = Path(__file__).resolve().parents[4] / "projects.json"
HISTORY = Path("/root/.codex/thread_history_1.sqlite")
REPO = "allen141/Codex-orchestration"
ROLES = ("implementation", "independent_review", "release_operator", "verification")


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def load_issue(number):
    release = json.loads(REGISTRY.read_text())["dashboard_release"]
    check(release["repository"] == REPO and str(number) in release["issues"], "Outside dashboard release")
    revision = release["issues"][str(number)]["revision"]
    state = json.loads((STATE / "coordinator.json").read_text())["dashboard_release"]
    claim = json.loads((STATE / f"codex_orchestration-{number}.json").read_text())
    target = str(UUID(state["supervisor"]))
    check(state["repository"] == claim["repository"] == REPO and state["enabled"]
          and state["revision"] == release["revision"]
          and state["issues"][str(number)]["revision"] == claim["revision"] == revision
          and claim["issue"] == number and claim["coordination"]["coordinator_thread_id"] == target,
          "Inactive or mismatched assignment")
    return target, claim


def notice(job, checkpoint, number, revision):
    check(checkpoint.get("thread_id", checkpoint.get("thread")) == job["thread_id"]
          and checkpoint.get("turn_id", checkpoint.get("turn")) == job["turn_id"]
          and checkpoint["issue"] == number and checkpoint["revision"] == revision
          and checkpoint["repository"] == REPO and job["role"] in ROLES
          and checkpoint["role"] == job["role"]
          and isinstance(checkpoint["transition_id"], str) and checkpoint["transition_id"],
          "Wrong checkpoint binding")
    event = checkpoint["status"]
    check(event in ("blocked", "candidate", "reviewed", "review_result", "verification_result"),
          "Not a terminal checkpoint")
    return f"{REPO} #{number} r{revision} {job['role']} {event}"


def write_record(path, obj):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        json.dump(obj, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def recorded_turn(target, marker):
    # Match only our fixed notice in user inputs. Never return conversation text.
    with sqlite3.connect(f"file:{HISTORY}?mode=ro", uri=True) as db:
        row = db.execute("""SELECT turn_id FROM thread_items WHERE thread_id=?
            AND item_type='userMessage' AND instr(item_json,?)>0 LIMIT 1""",
                         (target, marker)).fetchone()
    return row[0] if row else None


def deliver(target, key, summary):
    receipt = STATE / f"wake-{key}.json"
    marker = f"[dashboard-event:{key}]"
    text = f"{marker} {summary}. Reconcile the bound record and pending dashboard events once. Apply the approved release policy."
    with open(str(receipt) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        record = json.loads(receipt.read_text()) if receipt.exists() else {}
        if record.get("delivery") == "accepted":
            return record
        if record.get("delivery") == "uncertain":
            turn = recorded_turn(target, marker)
            if not turn:
                return record
        else:
            write_record(receipt, dict(delivery="pending", target=target, event=key))
            # Only retry before a mutating turn request. No model polling.
            for attempt in range(2):
                try:
                    req = connect()
                    info = req(2, "thread/resume", {"threadId": target, "excludeTurns": True})["thread"]
                    break
                except (OSError, EOFError, RuntimeError):
                    if attempt:
                        raise
            check(info["id"] == target, "Recipient changed")
            params = {"threadId": target, "input": [{"type": "text", "text": text}]}
            status = info["status"]["type"]
            if status == "active":
                with sqlite3.connect(f"file:{HISTORY}?mode=ro", uri=True) as db:
                    running = db.execute("""SELECT turn_id FROM thread_turns
                        WHERE thread_id=? AND status='inProgress'""", (target,)).fetchall()
                check(len(running) == 1, "Ambiguous active coordinator")
                params["expectedTurnId"] = running[0][0]
            else:
                check(status == "idle", "Coordinator unavailable")
            write_record(receipt, dict(delivery="uncertain", target=target, event=key))
            try:
                if status == "active":
                    turn = req(3, "turn/steer", params)["turnId"]
                else:
                    turn = req(3, "turn/start", params)["turn"]["id"]
            except (OSError, EOFError, RuntimeError):
                turn = recorded_turn(target, marker)
                if not turn:
                    raise
        record = dict(delivery="accepted", target=target, event=key, coordinator_turn=str(UUID(turn)))
        write_record(receipt, record)
        return record


def main():
    os.umask(0o077)
    check(len(sys.argv) == 2, "Expected dashboard issue number")
    number = int(sys.argv[1])
    target, claim = load_issue(number)
    sender = os.environ["CODEX_THREAD_ID"]
    job = claim["notification_binding"]
    check(sender == job["thread_id"] and sender != target
          and Path.cwd().samefile(job["worktree"]), "Wrong sender or worktree")
    turn = str(UUID(job["turn_id"]))
    path = Path(job["checkpoint"])
    check(not path.is_symlink() and path.resolve().parent == Path(job["artifact_root"])
          and path.is_file() and path.stat().st_size <= 65536, "Invalid checkpoint path")
    data = json.loads(path.read_text())
    check(data["transition_id"] not in claim["processed_events"], "Already processed")
    text = notice(job, data, number, claim["revision"])
    print(json.dumps(deliver(target, f"{number}-{turn}", text)))


def connect():
    import socket, struct, json, os, base64, time
    from pathlib import Path
    sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    sock.settimeout(20)
    sock.connect('/mnt/cache/.codex-remote/home/app-server-control/app-server-control.sock')
    key=base64.b64encode(os.urandom(16)).decode()
    sock.sendall(('GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: '+key+'\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
    stream=sock.makefile('rb')
    status=stream.readline()
    check(status.startswith(b'HTTP/1.1 101 '), 'App handshake failed')
    while stream.readline().strip():
        pass
    def send(obj,op=1):
        data=json.dumps(obj,separators=(',',':')).encode() if op==1 else obj
        n=len(data)
        head=bytes([0x80|op,0x80|(n if n<126 else 126 if n<65536 else 127)])
        if n>=126: head+=struct.pack('!H' if n<65536 else '!Q',n)
        mask=os.urandom(4)
        sock.sendall(head+mask+bytes(c^mask[i%4] for i,c in enumerate(data)))
    def receive():
        pieces=[]
        while True:
            head=stream.read(2)
            if not head: raise EOFError('closed')
            op=head[0]&15;n=head[1]&127
            if n==126:n=struct.unpack('!H',stream.read(2))[0]
            if n==127:n=struct.unpack('!Q',stream.read(8))[0]
            mask=stream.read(4) if head[1]&128 else None
            data=stream.read(n)
            if mask:data=bytes(c^mask[i%4] for i,c in enumerate(data))
            if op==9: send(data,10);continue
            if op==8: raise EOFError('closed')
            if op==10: continue
            pieces.append(data)
            if head[0]&128:return json.loads(b''.join(pieces))
    def req(i,method,params):
        send({'jsonrpc':'2.0','id':i,'method':method,'params':params})
        while True:
            msg=receive()
            if msg.get('id')==i:
                if 'error' in msg:raise RuntimeError(str(msg['error']))
                return msg['result']
    req(1,'initialize',{'clientInfo':{'name':'issue-notify','version':'1.0'},'capabilities':{'experimentalApi':True}})
    send({'jsonrpc':'2.0','method':'initialized'})
    return req


if __name__ == "__main__":
    main()
