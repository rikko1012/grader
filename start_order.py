"""start-1223: what the website does in its first minutes, and how it stops.

The order (SCOUT_START_ORDER, default on; "0" = everything at once, as before). About twenty threads used to start in the same second
and shared two processors with the first boards: the first NBA answer took up to 75 s. Now the port answers first, then independent board
reads overlap within the memory budget (SCOUT_PARALLEL_START_0102=0 restores serial start), then pictures, and whatever only the server itself wants starts one after another: a step begins when the one
before it says it is done, or after that step's own limit, so nothing can hold the rest back for ever. state() shows on the admin page
when each step began and how long it was waited for; memprof.json?action=cpu shows the processor time of every thread.

The stop. Python is the container's first process, and Linux ignores SIGTERM for a first process that has no handler: every release
waited until Render killed it, and nothing could be saved. on_signal() asks for the stop, stop() writes what the next process can use
(board_handoff) within SAVE_S, lets answers that are being sent finish, and the process ends. The very first thing written is the note
that the stop was asked for (orderly_stop): without it the next process tells the owner about a restart without a release."""
import os
import queue
import signal
import threading
import time
import traceback

import orderly_stop

SAVE_S = 4.0                 # a slow disk never holds the restart up: after this the process ends without the file
LAST_ANSWERS_S = 1.0
ASKED = queue.SimpleQueue()  # its put() is safe inside a signal handler (threading.Event.set() is not)
STATE = {"began": None, "steps": [], "over": False, "stopping": False}


def on():
    return os.environ.get("SCOUT_START_ORDER", "1").strip().lower() not in ("0", "false", "off", "no")


def parallel_boards():
    if not on() or os.getenv("SCOUT_PARALLEL_START_0102", "1") != "1":
        return False
    try:
        import membudget
        return membudget.optional_room()
    except Exception:
        return False


class Queue:
    """Steps that wait their turn. what: a thread that has not been started, or a function (then the step is that call itself).
    done: a function that says the step's first round is over (default: its thread has ended). most: seconds it may hold the next one."""

    def __init__(self, clock=time.monotonic, nap=time.sleep):
        self.steps, self.clock, self.nap = [], clock, nap
        self.t0 = clock()

    def add(self, name, what, done=None, most=20.0):
        self.steps.append((name, what, done, most))

    def _begin(self, name, what):
        """-> the thread of this step, None when it could not begin. A step that fails never stops the ones after it."""
        try:
            t = what if isinstance(what, threading.Thread) else threading.Thread(target=self._call, args=(name, what), name=name, daemon=True)
            t.start()
            return t
        except Exception:                                # noqa: BLE001
            traceback.print_exc()
            return None

    @staticmethod
    def _call(name, fn):
        try:
            fn()
        except Exception:                                # noqa: BLE001
            print("start step", name, "failed", flush=True)
            traceback.print_exc()

    def run(self):
        STATE["began"] = time.time()
        i = 0
        while i < len(self.steps):
            # Start the two board sources on the same tick. Keep their separate
            # limits and leave unrelated CPU jobs behind both first passes.
            pair = (self.steps[i][0] == "nba-nfl" and i + 1 < len(self.steps)
                    and self.steps[i + 1][0] == "other boards" and parallel_boards())
            group = self.steps[i:i + (2 if pair else 1)]
            i += len(group)
            running = []
            for name, what, done, most in group:
                t0 = self.clock()
                row = {"step": name, "at_s": round(t0 - self.t0, 1), "held_s": None, "why": None}
                STATE["steps"].append(row)
                running.append((row, self._begin(name, what), done, t0, most))
            while running:
                remaining = []
                for row, t, done, t0, most in running:
                    if t is not None and on():
                        try:
                            complete = done() if done is not None else not t.is_alive()
                        except Exception:
                            complete = False  # a broken probe cannot delay another step past its own deadline
                        if not complete and self.clock() - t0 < most:
                            remaining.append((row, t, done, t0, most))
                            continue
                        row["why"] = "done" if complete else "limit"
                    row["held_s"] = round(self.clock() - t0, 1)
                running = remaining
                if running:
                    self.nap(0.25)
        STATE["over"] = True
        print("start order: " + ", ".join(f"{r['step']} {r['at_s']:.0f}s+{r['held_s']:.0f}" for r in STATE["steps"]), flush=True)

    def start(self):
        if not on():
            for name, what, _, _ in self.steps:
                self._begin(name, what)
            return None
        t = threading.Thread(target=self.run, name="start-order", daemon=True)
        t.start()
        return t


def boards_with_games(srv):
    """First the boards members were reading when the last process stopped, then every other sport that is switched on, one
    at a time, through the same shared read a member's request uses. A sport with no lines costs one short read."""
    import board_handoff
    import league_ready
    import workspace_api as api
    if not any(os.environ.get(k, "").strip().lower() in ("1", "true", "yes", "on", "owner") for k in ("SPORTS_API", "SPORTS_UI")):
        return
    here = [s for s in ("soccer", "tennis") if os.getenv(f"SCOUT_{s.upper()}_ENABLED") == "1"] + list(api._new_on())
    league_ready.used()
    for sport in [s for s in board_handoff.FIRST if s in here] + [s for s in here if s not in board_handoff.FIRST]:
        try:
            if sport in league_ready.LEAGUES and league_ready.on():
                if on() and os.getenv("SCOUT_PARALLEL_START_0102", "1") == "1":
                    # Same reservation, contention handling and proof checks as a regular pass.
                    league_ready.refresh(srv, sport, api._ready_board, api._league_snapshot, scheduled=True, peers=True)
                else:
                    league_ready.refresh(srv, sport, api._ready_board, api._league_snapshot)
            else:
                api._adapter(sport).snapshot(srv, sport)
        except Exception:                                # noqa: BLE001 - the member's own read says what is wrong
            pass


def pictures(srv):
    """The picture lists of the boards that are there, so the first card shows faces at once."""
    import img_index
    import spent
    for sport in ("nba", "nfl", "soccer", "nhl", "cfb", "cbb"):
        if spent._snap(sport) is not None:
            try:
                img_index.index(srv, sport, wait=True)
            except Exception:                            # noqa: BLE001 - pictures are optional
                pass


def state():
    import board_handoff
    return {"on": on(), **STATE, "handoff": board_handoff.state()}


def on_signal():
    """From the main thread only (Python allows nothing else)."""
    def asked(*_):
        ASKED.put("stop")
        orderly_stop.asked()                             # only for the signal: a web server loop that ends by itself is no orderly stop
    signal.signal(signal.SIGTERM, asked)


def wait_for_stop():
    """The main thread's whole job once everything runs. Returns when the process is asked to stop."""
    while True:
        try:
            ASKED.get(timeout=1.0)                       # a time limit so that Ctrl+C works on Windows too
            return
        except queue.Empty:
            pass


def stop(srv, folder, end=os._exit, nap=time.sleep):
    """Save, let the last answers go out, end. Everything else on disk is written the way a sudden end already allows for."""
    import board_handoff
    STATE["stopping"] = True
    t0 = time.monotonic()

    def work():
        try:
            done = board_handoff.save(srv, folder)
            print(f"stop: saved {[r['sport'] for r in done]} in {time.monotonic() - t0:.2f} s", flush=True)
        except Exception:                                # noqa: BLE001 - the next start is then as before
            traceback.print_exc()
        try:
            import boot_boards
            boot_boards.flush(max(0.1, SAVE_S - (time.monotonic() - t0)))
        except Exception:                                # noqa: BLE001
            pass
    try:
        t = threading.Thread(target=work, name="stop-save", daemon=True)
        t.start()
        t.join(SAVE_S)
    except BaseException:                                # noqa: BLE001 - no thread: end without the file
        pass
    nap(LAST_ANSWERS_S)
    orderly_stop.wait(t0 + SAVE_S + LAST_ANSWERS_S - time.monotonic())
    end(0)
