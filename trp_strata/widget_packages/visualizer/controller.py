"""Live system-output audio spectrum."""
from trp_strata.widget_engine import Controller as BaseController
from trp_strata.spectrum import SpectrumModel


class Controller(BaseController):
    interval = 80

    def mount(self, ctx):
        self.refresh(ctx)
        ctx.every(self.interval, lambda: self.refresh(ctx))

    def refresh(self, ctx):
        bars, error = ctx.model("audio-spectrum", SpectrumModel).view()
        status = error or ("LIVE OUTPUT" if max(bars, default=0) > .08 else "PLAY MUSIC")
        ctx.set_state(bars=list(bars), status=status)
