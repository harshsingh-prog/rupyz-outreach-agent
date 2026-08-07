"""
services
========
Application services that sit between the UI and the adapter.

``credentials``       layered, encrypted credential storage
``connection_test``   provider reachability checks
``job_runner``        threaded execution with progress and cancel
``search_service``    orchestrates one search run end to end
``export_service``    xlsx / csv / json generation and artifact registration
``analytics``         shapes history into chart-ready series
"""
