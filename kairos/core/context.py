class Context:
    def __init__(self, data, trade, clock):
        self.data = data
        self.trade = trade
        self.clock = clock

    def create_child_context(self, data, trade):
        return Context(data, trade, self.clock)
