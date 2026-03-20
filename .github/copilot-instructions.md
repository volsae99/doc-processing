# Project Instructions for GitHub Copilot

## Environment & Versions
- Target Python Version: 3.13.2
- Dependency Management: Use standard pip with virtual environments (.venv).
- Strict Rule: Do not suggest global package installations; always assume a virtual environment is active.

## Coding Standards
- Type Hinting: Use PEP 484 type hints for all function signatures.
- Style: Follow PEP 8 guidelines. Use double quotes for strings.
- Performance: Where applicable, utilize modern Python features like 'match' statements and f-strings.

## Architecture Preferences
- Database: Prioritize PostgreSQL with pgvector for AI-related data storage.
- Patterns: Use RAG (Retrieval-Augmented Generation) patterns for AI agent logic.
- Testing: Use pytest for unit and integration tests.