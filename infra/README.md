# AWS bootstrap

`bootstrap.yaml` creates, in one stack:

| Resource | Why |
|---|---|
| AWS Budget (USD 10/month, alerts at 50% actual and 100% forecast) | Cost guardrail for an innovation budget |
| S3 bucket `<project>-<account>-<region>` | Raw landing zone and Athena results (results expire after 7 days) |
| S3 table bucket `<project>-tables` | Managed Apache Iceberg storage (compaction and snapshot clean-up by AWS) |
| Athena workgroup (engine v3, 1 GB scan limit per query) | Prod engine; a runaway query cannot scan more than 1 GB |
| IAM role `<project>-github-ci` | Assumed by GitHub Actions through OIDC, **main branch only**. No AWS keys are stored anywhere |

## Deploy (AWS CloudShell, eu-west-1)

```bash
curl -sL https://raw.githubusercontent.com/alejandrocaldentey/dbt-iceberg-multi-engine/main/infra/bootstrap.yaml -o bootstrap.yaml
aws cloudformation deploy --stack-name dbt-iceberg-me --template-file bootstrap.yaml \
  --capabilities CAPABILITY_NAMED_IAM --region eu-west-1
aws cloudformation describe-stacks --stack-name dbt-iceberg-me --region eu-west-1 \
  --query "Stacks[0].Outputs" --output table
```

If the account already has the GitHub OIDC provider, add `--parameter-overrides CreateOidcProvider=false`.

Then enable the **S3 Tables integration with AWS analytics services** (S3 console → Table buckets) in **IAM access control** mode, so Athena sees the table bucket as the `s3tablescatalog/<bucket>` catalog.

## Tear down

Empty the lake bucket, delete the tables in the table bucket, then `aws cloudformation delete-stack --stack-name dbt-iceberg-me --region eu-west-1`.
