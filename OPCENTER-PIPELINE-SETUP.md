# Opcenter file deployment setup

This workflow is independent of `.github/workflows/deploy-helm-charts.yml`. It runs only for pushes to `master` whose changed paths match `opcenter-files/**`. Both workflows can start for such a push, because the existing infrastructure workflow accepts every push to `master`; they use separate permissions, auth configuration, environment values, and concurrency groups.

For pushes that change `opcenter-files/**`, the deployment workflow runs CodeQL first and deploys only if analysis succeeds. A separate CodeQL workflow scans pull requests to `master` and runs weekly; it does not deploy files.

## CodeQL and notifications

Both workflows scan C#, JavaScript/TypeScript, and Python with CodeQL build mode `none`. Generated and vendored paths are excluded in `.github/codeql/codeql-config.yml`. Findings are uploaded to the repository's **Security** tab. CodeQL analyzes supported source languages and does not scan arbitrary data/config files as code.

Enable **Code security** for the repository under **Settings → Security** if GitHub requires it for this repository's visibility or plan. CodeQL requires GitHub Actions and consumes Actions minutes. No SonarQube credentials are needed.

For email notifications, watch the repository with **Security alerts** enabled (or **All Activity**) and enable email delivery for watched repositories in [GitHub notification settings](https://github.com/settings/notifications). GitHub controls notification eligibility, recipients, and delivery preferences; this workflow cannot send arbitrary email addresses directly. Assigning a code scanning alert to a repository user also notifies that user.

Enable GitHub secret scanning separately if you also want leaked credential detection; CodeQL is source code analysis.
## Behavior

`.github/scripts/opcenter_file_deploy.py` compares the push `before` and `after` SHAs using a NUL-delimited, rename-aware Git diff. It processes only added, modified, and type-changed paths under `opcenter-files/`. A rename deploys its destination while the old Azure path is left alone. Deleted paths are ignored. Filenames containing spaces are kept as NUL-delimited arguments and passed to subprocesses without shell parsing. Initial pushes (zero/missing `before` SHA) consider tracked files at the pushed commit; existing Azure files are still backed up before replacement.

For each file, the script checks Azure Files. Existing files are downloaded, written to a unique S3 key containing UTC year/month, GitHub username (or `unknown`), commit SHA, and the exact path, verified by object length, and only then replaced. New files skip the backup. Parent directories are created individually. Uploads are verified by downloading the exact file and comparing SHA-256. No remote deletes or directory synchronization are performed. A GitHub Actions job summary records developer username when the GitHub commit API identifies it, Git author name/email, commit metadata, and per-file outcome. A failure for one file is recorded and processing continues; any failed file fails the job.

## Repository configuration

Configure these repository variables:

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

Review the workflow, script, secret scopes, AWS role, and Azure access before merging. Do not test against production credentials. A safe integration test needs a disposable Azure file share and disposable S3 bucket/role; exercise a modified file, a new file, multiple directories, outside-path change, deletion, rename, multiple commits, names with spaces, denied S3 writes, and denied Azure writes. Local Git change selection can be checked by invoking the script's `changed` logic in a temporary Git repository; cloud calls require mocks or disposable infrastructure.

The CodeQL workflows use GitHub's maintained `v4` major release. The existing infrastructure workflow's action references were not changed.

## Restore

Use the recorded backup key from the workflow run (prefix, date, username, commit SHA, and relative file path). Download that exact object with an operator identity that has read access, then review and restore the single file to the matching Azure share path. Do not bulk-sync the backup prefix.

## Troubleshooting

- Missing configuration: add the repository variables and the dedicated `OPCENTER_FILES_AZURE_STORAGE_ACCOUNT_KEY` secret.
- AWS assume-role failure: verify the provider audience, exact repository/branch trust subject, and role ARN variable.
- CodeQL failure: check that GitHub Actions and Code Security are enabled, inspect the CodeQL workflow run, and verify the language/build configuration.
- S3 failure: verify the bucket region, prefix-scoped `PutObject`/`GetObject` rights, and bucket policy. Azure replacement is skipped for the affected existing file if backup did not verify.
- Azure failure: verify share/account naming and key access; management-plane roles alone do not grant file data access.
- Wrong changed path: check the push's `before` SHA availability and Git rename detection in the run logs/summary.
- Username shown as `unknown`: GitHub does not associate the commit email with an account or API lookup was unavailable; author name and email remain recorded.