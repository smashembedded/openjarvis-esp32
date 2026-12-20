# Diagram Conventions

- Every architecture diagram has an editable `.dot` source; generate SVG files from DOT.
- Use descriptive filenames and do not edit generated SVG files manually.
- Preserve the Smash Embedded identity: dark navy background, cyan project components, purple external dependencies, dark hardware blocks with cyan details, sans-serif text, and directional connections.
- Keep external dependencies visually distinct from project-owned components.

Generate the system architecture diagram with:

```bash
dot -Tsvg system-architecture.dot -o system-architecture.svg
```
