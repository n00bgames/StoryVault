# StoryVault

[![Early access](https://img.shields.io/github/v/release/n00bgames/StoryVault?include_prereleases&label=early%20access&color=8069dc)](https://github.com/n00bgames/StoryVault/releases)
[![Tests](https://github.com/n00bgames/StoryVault/actions/workflows/test.yml/badge.svg)](https://github.com/n00bgames/StoryVault/actions/workflows/test.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-7063ae)](LICENSE)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2365a0)
![SQLCipher](https://img.shields.io/badge/storage-SQLCipher-317865)

**Keep a project's facts, decisions and open questions together on your own machine.** StoryVault is an encrypted local workspace for fiction, nonfiction and software projects. Track what the reader knows, why a design changed or which test still needs to pass. Give a local AI assistant a project brief when you want a second pair of eyes.

[Install](#install) · [Customize](#customize) · [Connect STRATA and VCM](docs/strata-vcm.md) · [Back up](#backup-and-restore) · [Offline guide](README.html)

![The Last Ferry project with characters, places and continuity notes](docs/project.png)

*The Last Ferry and Northwind are fictional. All examples and screenshots use simulated data.*

## Install

Use a recent Docker Compose v2 installation with Linux containers. The tested target is Linux x86-64, including Docker Desktop on Windows. The image uses Python 3.12, Flask and SQLCipher. No model, cloud account, GPU or separate database server is required.

```sh
git clone https://github.com/n00bgames/StoryVault.git
cd StoryVault
docker compose up -d --build --wait
```

Open [StoryVault on this computer](http://127.0.0.1:8123) and create the master account immediately. The first person to complete setup controls this vault. Choose a unique password and keep it in a password manager.

- **Check startup** with `docker compose ps`. If port 8123 is in use, put `STORYVAULT_PORT=18123` in a local `.env` file before starting. The optional STRATA reader expects the default port.
- **Stop** with `docker compose down`. The named volume remains. Do not add `-v` unless you intend to erase the volume.
- **Start again** with `docker compose up -d --wait` from the same folder. Renaming the folder can change Compose's project name and select a different volume.

## First project

1. Select **+ New project**. Give the project a short premise.
2. Select **+ Element**. Try a character with a goal, a place with a constraint, and a plot beat tagged `chapter`. Search by name, tag, content or custom value.
3. Mark a new idea **Proposed**. Move it to **Approved** when accepted. Use **Canonical** for facts later work must respect. Keep abandoned directions under **Rejected**.
4. Open **Digest** for a Markdown brief. The default writing layout groups chapter summaries, characters, locations and other material. Customized layouts group entries by your type labels.
5. Use **Users** to grant a separate account view or edit access to individual projects. A private element is visible to its author and the master. Editors can change shared entries. Viewers can read, export and copy whatever they can see.

![Editing an element with review status, tags and private visibility](docs/element.png)

## Genre presets

Save multiple prompts under **Presets**. Give a mystery a tight viewpoint, set a documentary voice for nonfiction or define a code review checklist. Each account has its own library. **Use VCM starter** seeds an editable prompt for optional AI sessions.

**Apply to project** publishes a snapshot to authorized readers through the digest. Editing or deleting the library item leaves that snapshot in place. Reapply to refresh it or use **Remove from project** to withdraw it.

![A private library with an applied coastal mystery preset](docs/presets.png)

## Customize

The master account controls **Customize**. Appearance is shared across the installation. Fields and element types belong to the selected project.

| Control | Effect |
| --- | --- |
| Appearance | Rename the app, choose the book or code mark, or upload a PNG, JPEG or WebP up to 4 MB. The sign-in screen and browser tab use the same branding. |
| Fields | Rename built-in labels. Add, rename or delete short and long text fields. Renaming preserves values. |
| Element types | Add, rename or remove categories. Removing a type moves its entries to the fallback category. The fallback can be renamed. |
| Software project | Preview a layout for components, milestones, specifications and tests. Add Owner, Issue ID and Acceptance criteria. Save the project layout to apply it. |

Name and type keep each entry identifiable. The privacy control stays available. You can remove tags, content and review status. **Confirmed field deletion clears that field throughout the project**, including private entries. Removing review status resets decisions to proposed. Adding the field back starts empty. Back up before changing a populated layout.

![Project field editor with a custom iteration field](docs/fields.png)

## From manuscript to web app

Call the installation *Code Vault* and choose **Software project** in a new project. Record a design rule, link a component to an issue and write the acceptance criteria. Give a reviewer view access. At handoff, open the digest and decide what to test next. Keep source code in Git, build results in CI and the reasoning behind decisions here.

![Code Vault with eight simulated web application records](docs/software.png)

## Local AI sessions

StoryVault works independently. [VCM](https://github.com/n00bgames/vcm) also runs independently of StoryVault. If you use both, StoryVault holds project records while VCM carries selected preferences and next actions between sessions.

[Connect StoryVault to STRATA and VCM](docs/strata-vcm.md) shows how to grant a read-only account access to one project, configure both MCP servers, and test a handoff one model at a time. The reader cannot edit the project. Review proposed changes in the browser. Check where your model and chat client send or log tool results.

## Backup and restore

1. As master, open **Backup**. Choose a strong, separate password of at least 12 characters. Download the encrypted database and store a second copy away from this machine.
2. Test recovery in a separate installation with a different Compose project name, volume and port. Complete setup there to access the backup dialog.
3. Select the backup file, supply its password and confirm replacement. Import replaces the whole destination vault and signs users out. Sign in with the accounts saved in the backup.

The portable backup limit is 255 MiB. Only restore trusted files. **Export** downloads readable, unencrypted project JSON, including visible elements and their layout. It cannot restore a vault. A digest is readable text too.

## Privacy and limits

- This early release binds to loopback and is intended for a trusted local computer. Keep it off the public internet. The built-in server handles one request at a time.
- SQLCipher encrypts the database. By default the database and generated key file share the Docker volume. Anyone who can copy both or control Docker can access the vault. Protect the host and use disk encryption where appropriate.
- The optional `VAULT_KEY` environment variable overrides the generated key if explicitly passed into the container. Keep it stable and outside version control. Changing it does not rotate existing data.
- The application name and icon appear before sign-in. Keep them free of sensitive details. Do not include real drafts, credentials, database files or unredacted screenshots in public issues.

## Update and test

Create and verify a backup before upgrading. Review the [release notes](https://github.com/n00bgames/StoryVault/releases) and run these commands in an unmodified checkout.

```sh
git pull --ff-only
docker compose up -d --build --wait
```

Run the same isolated check as CI in a POSIX shell. It creates a temporary database and exercises access control, presets, layout changes, export, backup and restore. The wrong-password case deliberately triggers a SQLCipher diagnostic.

```sh
docker build -t storyvault-test .
docker run --rm -i --network none --read-only --tmpfs /tmp storyvault-test python - < tests/test_vault.py
```

## License

[Apache License 2.0](LICENSE). Feedback on the [issue tracker](https://github.com/n00bgames/StoryVault/issues) is welcome. Include the release version, operating system, Docker Compose version and steps using fictional data.
