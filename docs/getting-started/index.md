---
last_verified: 2026-11-05
---

# Getting Started

Welcome to Michelangelo AI! Whether you're evaluating the platform or ready to build your first ML pipeline, you're in the right place.

Want a single ordered path instead of a menu? The **[Learning Paths](./learning-paths.md)** page sequences the docs into three role-based tracks — ML Engineer, Operator, and Contributor — each with time estimates and a clear endpoint.

## Choose your path

### I want to understand what Michelangelo AI does

Start here if you're evaluating the platform or want to learn the key concepts before diving in. Takes about 15 minutes.

- **[Overview](./overview.md)** — What Michelangelo AI is, how it works, and how familiar ML tools map to it
- **[Michelangelo AI vs. Alternatives](./compare-alternatives.md)** — How Michelangelo AI compares with MLflow, Kubeflow, Ray, Airflow, and Flyte, and when each fits
- **[Core Concepts and Key Terms](./core-concepts-and-key-terms.md)** — Projects, workflows, tasks, and the key terms you'll encounter
- **[System Architecture](./architecture.md)** — How the control plane, offline pipelines, and online serving fit together, and which controller owns each resource
- **[MLOps Glossary](./glossary.md)** — Alphabetical reference for all Michelangelo AI terms, plus a concept mapping table for users coming from MLflow, Kubeflow, Ray, Airflow, or Flyte

### I want to set up and start building

Ready to get hands-on? Follow these guides in order. The first sandbox setup takes 30–60 minutes, most of it image pulls; later recreates take 5–10 minutes.

1. **[Sandbox Setup](./sandbox-setup.md)** — Set up a local Michelangelo AI cluster with all services running (30–60 min on first run)
2. **[Getting Started with Pipelines](../user-guides/getting-started/getting-started.md)** — Build and run your first ML pipeline (~30 min)
3. **[Browse Examples](../user-guides/examples/index.md)** — 12 end-to-end workflows: XGBoost, BERT, GPT fine-tuning, batch inference, and more

### Reference

- **[Sandbox Ports and Endpoints](./ma-sandbox-ports-and-endpoints.md)** — Service ports and URLs for your local sandbox
- **[Python IDE Setup](./setup-python-ide.md)** — Configure VS Code, Cursor, or PyCharm for the Michelangelo AI SDK

### For contributors

Building on Michelangelo AI's core platform? These guides cover the contributor development workflow:

- **[Go and Bazel Setup](../contributing/dev-environment.md)** — IDE setup for Go backend development
- **[Custom Docker Images](../contributing/custom-docker-images.md)** — Build and test images from feature branches
