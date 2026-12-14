# Examples

`deploy.yaml` is the test Deployment used in the 2-minute trial. `github-actions.yml` uses the GitHub Action, which was run on a kind cluster with a healthy and a broken Deployment.

`gitlab-ci.yml`, `argocd-postsync-job.yaml` and `rbac.yaml` are untested. They have not been run against a GitLab runner, an Argo CD installation or a restricted identity, so check them before relying on them.
