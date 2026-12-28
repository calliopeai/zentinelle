"""Pure-Python Prometheus text exposition format 0.0.4 helpers."""
from typing import Iterable, Mapping, Optional, Sequence, Tuple, Union

PROMETHEUS_CONTENT_TYPE = 'text/plain; version=0.0.4; charset=utf-8'

Numeric = Union[int, float]
Sample = Tuple[Optional[Mapping[str, str]], Numeric]


def escape_label_value(value: str) -> str:
    """Escape a Prometheus label value according to exposition format 0.0.4."""
    return (
        str(value)
        .replace('\\', '\\\\')
        .replace('\n', '\\n')
        .replace('"', '\\"')
    )


def format_labels(labels: Optional[Mapping[str, str]]) -> str:
    """Render a label mapping as `{k="v",...}` or an empty string."""
    if not labels:
        return ''
    parts = [
        f'{key}="{escape_label_value(val)}"'
        for key, val in sorted(labels.items())
    ]
    return '{' + ','.join(parts) + '}'


def format_metric_line(
    name: str,
    value: Numeric,
    labels: Optional[Mapping[str, str]] = None,
) -> str:
    """Render a single Prometheus metric sample line."""
    label_str = format_labels(labels)
    if isinstance(value, bool):
        rendered = '1' if value else '0'
    elif isinstance(value, int):
        rendered = str(value)
    else:
        rendered = f'{float(value):.6f}'.rstrip('0').rstrip('.')
        if rendered in ('', '-0'):
            rendered = '0'
    return f'{name}{label_str} {rendered}'


def render_metric_family(
    name: str,
    help_text: str,
    metric_type: str,
    samples: Iterable[Sample],
) -> Sequence[str]:
    """Render HELP, TYPE, and sample lines for a single Prometheus metric family."""
    lines = [
        f'# HELP {name} {help_text}',
        f'# TYPE {name} {metric_type}',
    ]
    for labels, value in samples:
        lines.append(format_metric_line(name, value, labels))
    return lines


def render_prometheus_metrics(
    families: Iterable[Tuple[str, str, str, Iterable[Sample]]],
) -> str:
    """Render multiple metric families into a Prometheus 0.0.4 exposition payload."""
    lines = []
    for name, help_text, metric_type, samples in families:
        lines.extend(render_metric_family(name, help_text, metric_type, samples))
    return '\n'.join(lines) + '\n'
