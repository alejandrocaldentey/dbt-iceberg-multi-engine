# ADR 0002 — AWS bootstrap as one CloudFormation stack, OIDC for CI

- **Status:** Accepted — signed by Alejandro Caldentey on 2026-12-09.
- **Deciders:** Alejandro Caldentey
- **Date:** 2026-12-06

## Decision

One stack (`infra/bootstrap.yaml`) holds a USD 10 monthly budget with e-mail alerts, a raw bucket,
an S3 table bucket, an Athena workgroup with a 1 GB scan limit per query and an IAM role that
GitHub Actions assumes through OIDC. The trust policy only accepts tokens from the `main` branch of
this repository, matched on GitHub's immutable owner and repository ids
(`repo:alejandrocaldentey@161498170/dbt-iceberg-multi-engine@1485770164:ref:refs/heads/main`); pull requests have no AWS access at all. The S3 Tables integration with the Glue
Data Catalog uses **IAM access control**, not Lake Formation: one engine team, no fine-grained grants
needed, fewer moving parts (Lake Formation can be switched on later).

## Alternatives

| Option | Why not |
|---|---|
| Terraform | Better for many environments; one stack in one account does not need state management |
| AWS CDK | Adds a build step and a language runtime for ~100 lines of YAML |
| Access keys in GitHub secrets | Long-lived credentials; OIDC tokens last one hour and are bound to the branch |

## Consequences

- ✅ Reproducible from zero with one command; deleting the stack removes everything but the data.
- ⚠️ The S3 Tables integration toggle is a one-off console action (documented in infra/README.md).
