"""One-shot App notification for the released historical dashboard pilot."""
import json
import os
import sys
from pathlib import Path
from uuid import UUID

STATE = Path("/mnt/user/codex-storage/state")
CLAIM = STATE / "codex_orchestration-28.json"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def notice(job, checkpoint):
    check(checkpoint.get("thread_id", checkpoint.get("thread")) == job["thread_id"]
          and checkpoint.get("turn_id", checkpoint.get("turn")) == job["turn_id"]
          and checkpoint["issue"] == 28 and checkpoint["revision"] == 2
          and checkpoint["repository"] == "allen141/Codex-orchestration"
          and checkpoint["role"] == job["role"]
          and checkpoint.get("transition_id"), "Wrong checkpoint binding")
    event = checkpoint["status"]
    check(event in ("blocked", "candidate", "reviewed", "review_result", "verification_result"),
          "Not a terminal checkpoint")
    return (f"allen141/Codex-orchestration #28 r2 {job['role']} {event} "
            f"turn {UUID(job['turn_id'])}. Reconcile the assigned checkpoint once "
            "under current policy. Preserve all holds.")


def main():
    os.umask(0o077)
    probe = sys.argv[1:] == ["--probe"]
    check(probe or len(sys.argv) == 1, "Unexpected arguments")
    claim = json.loads(CLAIM.read_text())
    phase = json.loads((STATE / "coordinator.json").read_text())["phase_one"]
    target = str(UUID(phase["supervisor"]))
    check(target == claim["coordination"]["coordinator_thread_id"]
          and phase["revision"] == claim["revision"] == 2 and phase["issue"] == 28,
          "Coordinator mismatch")
    sender = os.environ["CODEX_THREAD_ID"]
    role = "reviewer" if sender == claim["reviewer"]["thread_id"] else "repair_intent"
    job = claim[role]
    check(sender == job["thread_id"] and sender != target
          and Path.cwd().samefile(job["worktree"]), "Wrong sender or worktree")
    if probe:
        check(claim.get("wake_probe", {}).get("thread_id") == sender
              and claim["wake_probe"]["status"] == "armed", "Probe not armed")
        turn = str(UUID(claim["wake_probe"]["prior_turn"]))
        text = ("Issue #28 r2 developer-authorized notification test only. "
                "Reply WAKE_OK and end immediately. No tools, dispatch or state changes. "
                "The supervising chat owns this recovery.")
    else:
        turn = str(UUID(job["turn_id"]))
        path = Path(job["checkpoint"])
        check(not path.is_symlink() and path.resolve().parent == Path(job["artifact_root"])
              and path.stat().st_size <= 65536, "Invalid checkpoint path")
        data = json.loads(path.read_text())
        check(data["transition_id"] not in claim["processed_events"], "Already processed")
        text = notice(job, data)
    receipt = STATE / ("wake-28-" + ("probe-" if probe else "") + turn + ".json")
    if receipt.exists():
        print(receipt.read_text())
        return
    req = connect()
    result = req(2, "thread/resume", {"threadId": target, "excludeTurns": True})
    check(result["thread"]["id"] == target and result["thread"]["status"]["type"] == "idle",
          "Coordinator unavailable or busy. Reconcile before retry.")
    # Exclusive intent prevents duplicate sends even after a lost reply.
    with receipt.open("x") as out:
        print(json.dumps({"delivery": "uncertain", "source_turn": turn}), file=out)
        out.flush()
        os.fsync(out.fileno())
    result = req(3, "turn/start", {"threadId": target, "input": [{"type": "text", "text": text}]})
    record = json.dumps({"delivery": "accepted", "source_turn": turn,
                         "coordinator_turn": str(UUID(result["turn"]["id"]))})
    tmp = receipt.with_suffix(".tmp")
    with tmp.open("x") as out:
        print(record, file=out)
    tmp.replace(receipt)
    print(record)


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
    assert b'101' in status,status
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
            if not head: raise RuntimeError('closed')
            op=head[0]&15;n=head[1]&127
            if n==126:n=struct.unpack('!H',stream.read(2))[0]
            if n==127:n=struct.unpack('!Q',stream.read(8))[0]
            mask=stream.read(4) if head[1]&128 else None
            data=stream.read(n)
            if mask:data=bytes(c^mask[i%4] for i,c in enumerate(data))
            if op==9: send(data,10);continue
            if op==8: raise RuntimeError('closed')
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
