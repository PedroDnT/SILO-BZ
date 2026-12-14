"""The report's sections, one module per section: the view projection and the HTML that reads it, side by side.

A section module holds ``project(eng, ...)``, which copies its block of the engine JSON into the report's view
(``adapt.to_view`` calls it), and ``render(view)``, which turns that block of the view into HTML (``render.render_html``
calls it), with the helpers only that section uses. ``_view`` and ``_html`` hold the helpers the sections share.
``adapt`` and ``render`` import every name back under the one it had there, so their callers are unchanged.
"""
