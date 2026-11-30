# Opcenter file deployment setup

This workflow is independent of `.github/workflows/deploy-helm-charts.yml`. It runs only for pushes to `master` whose changed paths match `opcenter-files/**`. Both workflows can start for such a push, because the existing infrastructure workflow accepts every push to `master`; they use separate permissions, auth configuration, environment values, and concurrency groups.

The `sonar-analysis` job runs first and must succeed before `deploy-changed-files` can start (`needs: sonar-analysis`). SonarScanner waits up to 10 minutes for the SonarQube Cloud Quality Gate (`sonar.qualitygate.wait=true`); scanner errors, authentication errors, service failures, and a failed/timed-out Quality Gate fail the job. The deployment job has no `always()` condition and is explicitly conditional on a successful scan.

## SonarQube Cloud setup

1. Create/sign in to a SonarQube Cloud account at [sonarcloud.io](https://sonarcloud.io/) and authorize the `Gowthamdccpl/Azure-Deployments` GitHub organization/repository.
2. Import/create the project from this repository. Choose the actual project key and organization key shown by SonarQube Cloud; neither is committed here.
3. Create a SonarQube Cloud user token with analysis permission for this project. Add it as the GitHub Actions repository secret `SONAR_TOKEN`. Never add it to repository files or logs.
4. Add repository variables `SONAR_ORGANIZATION` and `SONAR_PROJECT_KEY` with the exact values from SonarQube Cloud. Missing values fail the scan job and block deployment.
5. Configure the project's Quality Gate in SonarQube Cloud. Review its conditions (new-code vulnerabilities, bugs, maintainability, security hotspots, and duplication) and apply/assign it to this project. The scanner's wait flag enforces the result in the workflow.
6. View the analysis and Quality Gate in the project's SonarQube Cloud dashboard. The scanner action link is also available in the workflow logs.

`sonar-project.properties` restricts source analysis to `opcenter-files/`; Terraform, Helm, and workflow sources are outside the scan scope. No coverage paths are configured because this checkout has no corresponding coverage reports.

This checkout has no `opcenter-files/` directory, so its actual file types cannot be enumerated yet. The SonarScanner analyzes files for languages supported by the SonarQube Cloud analyzers enabled for the project (commonly JavaScript/TypeScript, HTML, XML, and C# with the .NET scanner/build context). Analysis is not uniform: plain CLI analysis may not provide full C# analysis for ASPX code-behind, PowerShell is not a standard first-party SonarQube Cloud language analyzer, and arbitrary vendor-specific configuration formats may be indexed only as text or ignored. The scanner reports recognized languages and unsupported/ignored files in its logs; review these after the first run and do not assume that every file was analyzed. For gaps, add purpose-specific checks such as PSScriptAnalyzer for PowerShell and format/schema validation for vendor XML/config files. No files are silently excluded by extension here; scanner support limitations are documented above.

Gitleaks is not added as a duplicate scanner: the mandatory Sonar scan includes its available security analysis, while secret detection is best handled by GitHub secret scanning/push protection or a dedicated Gitleaks scan. For leaked secrets, scan the full relevant Git history (not only the latest changed-file snapshot), because a deleted secret can remain in history; keep findings masked and rotate any exposed credential immediately. This pipeline does not print scan tokens or file contents.

## Behavior

`.github/scripts/opcenter_file_deploy.py` compares the push `before` and `after` SHAs using a NUL-delimited, rename-aware Git diff. It processes only added, modified, and type-changed paths under `opcenter-files/`. A rename deploys its destination while the old Azure path is left alone. Deleted paths are ignored. Filenames containing spaces are kept as NUL-delimited arguments and passed to subprocesses without shell parsing. Initial pushes (zero/missing `before` SHA) consider tracked files at the pushed commit; existing Azure files are still backed up before replacement.

For each file, the script checks Azure Files. Existing files are downloaded, written to a unique S3 key containing UTC year/month, GitHub username (or `unknown`), commit SHA, and the exact path, verified by object length, and only then replaced. New files skip the backup. Parent directories are created individually. Uploads are verified by downloading the exact file and comparing SHA-256. No remote deletes or directory synchronization are performed. A GitHub Actions job summary records developer username when the GitHub commit API identifies it, Git author name/email, commit metadata, and per-file outcome. A failure for one file is recorded and processing continues; any failed file fails the job.

## Repository configuration

Configure these repository variables (in addition to SonarQube values above):

| Name | Value |
|---|---|
| `OPCENTER_FILES_AZURE_STORAGE_ACCOUNT` | Azure Files storage account name |
| `OPCENTER_FILES_AZURE_FILE_SHARE` | Destination share name, e.g. `opcentershare` |
| `OPCENTER_FILES_AWS_REGION` | AWS region containing the backup bucket |
| `OPCENTER_FILES_AWS_BACKUP_BUCKET` | Dedicated backup bucket name |
| `OPCENTER_FILES_AWS_ROLE_ARN` | ARN of the dedicated deployment role |

Configure this repository secret:

| Name | Value |
|---|---|
| `OPCENTER_FILES_AZURE_STORAGE_ACCOUNT_KEY` | Key for the file deployment storage account |

SonarQube values: secret `SONAR_TOKEN`; variables `SONAR_ORGANIZATION` and `SONAR_PROJECT_KEY`.

These are new, separate settings. The workflow does not refer to the existing `AZURE_CREDENTIALS`, Windows credentials, or infrastructure variables. It also does not use AWS access keys. The Azure key is required because Azure Files REST/CLI file data operations do not generally accept Entra OIDC bearer tokens as a substitute for the storage shared key in this standalone runner flow; management-plane Contributor by itself does not grant share data access. Prefer a dedicated storage account/share with a dedicated key, restrict secret access to this repository and protected `master`, rotate the key, and keep it out of logs. If policy disallows shared keys, route deployment through a trusted Azure-hosted worker that uses a supported identity-based SMB/data-plane configuration.

## AWS OIDC

In the AWS account, create the GitHub OIDC identity provider `https://token.actions.githubusercontent.com` (audience `sts.amazonaws.com`) if it does not already exist. Create a dedicated IAM role and attach a policy scoped to the dedicated bucket and prefix. Example trust policy (replace no values in the repository trust subject; it is deliberately fixed):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {"Federated": "arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com"},
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": {
        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
        "token.actions.githubusercontent.com:sub": "repo:Gowthamdccpl/Azure-Deployments:ref:refs/heads/master"
      }
    }
  }]
}
```

Minimum bucket policy actions for the role:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": ["s3:PutObject", "s3:GetObject", "s3:HeadObject"],
    "Resource": "arn:aws:s3:::<DEDICATED_BUCKET>/opcenter-backups/*"
  }]
}
```

S3 `HeadObject` is authorized through `s3:GetObject`; no bucket listing or delete permission is needed. `PutObject` uses a conditional create to refuse replacing an existing backup key. Enable bucket versioning and encryption as additional recovery controls, and block public access.

## Azure identity and data permissions

The workflow deliberately uses no Azure service principal/OIDC credential and no existing infrastructure credential. Azure OIDC federation is normally useful for ARM management APIs, but the Azure Files file operations used here need a shared key in this runner implementation. If using an identity-capable Azure-hosted worker instead, configure a dedicated Entra app/service principal federated credential restricted to this repository and `refs/heads/master`, and grant only the Azure Files data-plane role needed for file read/write (for example, `Storage File Data Privileged Contributor` where applicable). Confirm that the chosen protocol and SDK actually support that identity mode; `Contributor` is management-plane only. Do not grant broad subscription Owner/Contributor to solve a data-plane denial.

## Testing and deployment

Review the workflow, script, secret scopes, AWS role, and Azure access before merging. This repository checkout does not include `opcenter-files/`, so there is no representative sample tree here. Do not test against production credentials. A safe integration test needs a disposable Azure file share and disposable S3 bucket/role; exercise a modified file, a new file, multiple directories, outside-path change, deletion, rename, multiple commits, names with spaces, denied S3 writes, and denied Azure writes. Local Git change selection can be checked by invoking the script's `changed` logic in a temporary Git repository; cloud calls require mocks or disposable infrastructure.

The action pins `actions/checkout`, `aws-actions/configure-aws-credentials`, and SonarSource's scan action to commit SHAs. The existing infrastructure workflow's action references were not changed.

## Restore

Use the recorded backup key from the workflow run (prefix, date, username, commit SHA, and relative file path). Download that exact object with an operator identity that has read access, then review and restore the single file to the matching Azure share path. Do not bulk-sync the backup prefix.

## Troubleshooting

- Missing configuration: add the repository variables and the dedicated `OPCENTER_FILES_AZURE_STORAGE_ACCOUNT_KEY` secret.
- AWS assume-role failure: verify the provider audience, exact repository/branch trust subject, and role ARN variable.
- Sonar failure: verify `SONAR_TOKEN`, `SONAR_ORGANIZATION`, and `SONAR_PROJECT_KEY`, repository authorization, project analysis permissions, service status, and the configured Quality Gate. Deployment is blocked on every scan failure.
- S3 failure: verify the bucket region, prefix-scoped `PutObject`/`GetObject` rights, and bucket policy. Azure replacement is skipped for the affected existing file if backup did not verify.
- Azure failure: verify share/account naming and key access; management-plane roles alone do not grant file data access.
- Wrong changed path: check the push's `before` SHA availability and Git rename detection in the run logs/summary.
- Username shown as `unknown`: GitHub does not associate the commit email with an account or API lookup was unavailable; author name and email remain recorded.
