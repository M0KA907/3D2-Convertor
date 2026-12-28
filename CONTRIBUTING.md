# Contributing to 3D2-Convertor

Contributions, bug reports, hardware testing, documentation corrections,
and performance improvements are welcome.

## Project Scope

3D2-Convertor aims to bring DOOM II to the 3DO Interactive Multiplayer
while preserving the characteristics of the original 3DO DOOM engine.

Contributions should prioritize:

- Compatibility with original 3DO hardware.
- Gameplay and visual fidelity.
- Stability and memory efficiency.
- Reproducible conversion and build processes.
- Maintainability and source provenance.

Please discuss substantial architectural changes or new features before
beginning implementation.

## Development

- Follow the existing code style and project structure.
- Keep changes focused on a single purpose.
- Avoid unnecessary dependencies.
- Preserve compatibility with supported Python versions.
- Avoid unrelated formatting changes and refactoring.
- Document changes to dependencies and upstream source revisions.

## Testing

Test your changes before submitting a pull request.

Where applicable, include:

- Operating system and Python version.
- Converter version or commit.
- Relevant input file revisions or checksums.
- Emulator and core versions.
- Physical hardware model.
- Expected and observed behavior.
- Performance measurements or reproduction steps.

Clearly distinguish emulator testing from physical hardware testing.
Disclose anything that could not be tested.

## Hardware Compatibility

Hardware compatibility reports are encouraged.

Please include the manufacturer, exact model number, converter version,
disc-loading method, and any observed issues.

A successful boot alone does not establish full gameplay compatibility.

## Copyright and Source Provenance

Do not submit:

- Proprietary game assets or WAD files.
- Retail or generated disc images.
- BIOS or firmware files.
- Proprietary SDK components.
- Third-party material without appropriate redistribution rights.

Third-party code must retain its applicable license and attribution.
Document its origin and revision where applicable.

## Pull Requests

1. Fork the repository.
2. Create a branch for your changes.
3. Make and test your changes.
4. Use descriptive commit messages.
5. Submit a pull request explaining the changes and testing performed.

## Security

Refer to [SECURITY.md](SECURITY.md) for vulnerability reporting.

## Licensing

Unless explicitly stated otherwise, contributions of original code
are submitted under the repository's MIT license.

Third-party components remain subject to their respective licenses.
