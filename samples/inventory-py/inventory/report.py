"""Build a plain-text stock report."""

from .stock import needs_reorder, total_value


def format_report(items):
    """Return the report as a string that ends with a newline."""
    lines = [f"Items: {len(items)}", f"Total value: {total_value(items):.2f}"]
    reorder = needs_reorder(items)
    if reorder:
        lines.append("Reorder:")
        for item in reorder:
            lines.append(f"  {item.sku}  {item.name}  ({item.quantity} left, level {item.reorder_level})")
    else:
        lines.append("Reorder: none")
    return "\n".join(lines) + "\n"
