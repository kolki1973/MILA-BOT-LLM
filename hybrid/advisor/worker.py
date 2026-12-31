"""One asynchronous advisor slot and one expiring urgent request; no game commands."""
from concurrent.futures import ThreadPoolExecutor
import logging
import time
from bridge.protocol import Request,Publisher

class AdvisorWorker:
    def __init__(self,advisor,publisher:Publisher,minimum_turn_interval=30,
                 minimum_wall_interval=3.0,deadline=20.0):
        self.advisor=advisor; self.publisher=publisher
        self.turn_interval=minimum_turn_interval; self.wall_interval=minimum_wall_interval
        self.deadline=deadline
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="qwen-advisor")
        self.pending=None
        self.urgent=None
        self.last_turn=None; self.last_time=None; self.last_seq=0
        self.log=logging.getLogger("mila.advisor")
        self.closed=False

    def submit(self,request:Request):
        request.validate()
        if self.closed or request.run!=self.publisher.run or request.seq<=self.last_seq:
            return "rejected"
        self.last_seq=request.seq
        now=time.monotonic()
        if request.reason in ("emergency","petrify","critical","damage","crowd","skills","shop"):
            urgent_deadline=now+min(self.deadline,4.5)
            # Never run multiple model calls simultaneously. Supersede queued
            # ordinary advice with one urgent request tied to the exact turn.
            if self.pending is not None:
                self.urgent=(request,urgent_deadline)
                return "emergency_queued"
            self._start(request,urgent_deadline)
            return "submitted"
        if self.pending is not None or self.urgent is not None: return "busy"
        if self.last_turn is not None and request.turn < self.last_turn+self.turn_interval:
            return "turn_cooldown"
        if self.last_time is not None and now-self.last_time<self.wall_interval:
            return "wall_cooldown"
        self._start(request,now+self.deadline)
        return "submitted"

    def _start(self,request,deadline):
        self.last_turn=request.turn; self.last_time=time.monotonic()
        self.pending=(request,self.pool.submit(self.advisor.choose,request),deadline)

    def _start_urgent(self,current_turn):
        if self.pending is not None or self.urgent is None:return None
        request,deadline=self.urgent; self.urgent=None
        if time.monotonic()>deadline:return (request,None,"expired")
        if current_turn is not None and current_turn!=request.turn:return (request,None,"stale")
        self._start(request,deadline)
        return None

    def poll(self,current_turn=None):
        """Never waits. Wall deadline and stale turn guard before publishing."""
        if self.pending is None:
            result=self._start_urgent(current_turn)
            if result is not None or self.pending is None:return result
        request,future,deadline=self.pending
        if not future.done():return None
        self.pending=None
        if self.urgent is not None:
            # Drop the old answer even when it happens to be the same turn.
            # The next poll starts the queued emergency, never overlaps it.
            return (request,None,"superseded")
        try: advice=future.result()
        except Exception as exc:
            self.log.warning("advisor failure: %s",type(exc).__name__)
            return (request,None,"error")
        if time.monotonic()>deadline:return (request,advice,"expired")
        if current_turn is not None and current_turn!=request.turn:
            return (request,advice,"stale")
        if advice.status!="ok":return (request,advice,"fallback")
        if advice.candidate not in request.candidates:return (request,advice,"rejected")
        self.publisher.publish(request,advice.candidate)
        return (request,advice,"published")

    def close(self):
        self.closed=True
        self.urgent=None
        # The HTTP client has a bounded timeout. No late marker after close.
        self.pool.shutdown(wait=True,cancel_futures=True)
        self.pending=None
