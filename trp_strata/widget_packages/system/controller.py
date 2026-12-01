"""Sample independent CPU, memory and filesystem metrics."""
from trp_strata.widget_packages.base import PollingController
from trp_strata.widgets.system import SystemStats


class Controller(PollingController):
    def refresh(self, ctx):
        values = ctx.model("system", SystemStats).sample()
        metrics = []
        for name, value in values.items():
            fraction = min(1, max(0, value or 0))
            metrics.append({
                "id": name,
                "value": fraction,
                "available": value is not None,
                "text": f"{value:.0%}" if value is not None else "—",
                "waiting": value is None,
                "segments": [{"id": index, "filled": value is not None and index < round(fraction * 12)}
                             for index in range(12)],
            })
        ctx.set_state(metrics=metrics)
