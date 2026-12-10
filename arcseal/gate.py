from .errors import RequestError


class IntakeGate:
    def __init__(self):
        self.epoch = 1
        self.accepting = True
        self.fault = False

    def status(self, pending):
        if self.fault:
            return "faulted"
        if self.accepting:
            return "open"
        return "draining" if pending else "closed"

    def set_accepting(self, expected, accepting):
        if expected != self.epoch:
            raise RequestError(409, "stale_gate")
        if self.fault:
            raise RequestError(409, "faulted_gate")
        if accepting != self.accepting:
            self.epoch += 1
            self.accepting = accepting

    def fail(self):
        self.accepting = False
        self.fault = True
        self.epoch += 1
