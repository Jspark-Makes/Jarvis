# Neo website

The static product site is in `website/` and is published at:

https://jspark-makes.github.io/Jarvis/

`.github/workflows/deploy-site.yml` publishes it on changes to `website/` on
`master`. In the GitHub repository, Pages must use **Settings → Pages → Build
and deployment → Source → GitHub Actions**. The workflow's URL is also shown
in its successful deployment run.

The site links to the GitHub Releases page for downloads. It does not contain
API keys, SMTP credentials, user email addresses, or local configuration.
