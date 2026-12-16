# Happain thesis creator

This DeerFlow extension handles Happain Flow thesis template validation, planning artifacts, prototype review and local development. Install it in the Gateway environment and enable `happain_thesis_creator:install` in its operator configuration. The Happain Flow guide at `docs/guide/thesis-creator.md` describes the environment variables, template contract and deployment.

Run `python -m pytest tests -q` with the extension installed in a DeerFlow Gateway Python environment. The tests use temporary files and simulated providers.
