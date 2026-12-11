LI-Match synthetic private document bundle

Contents:
- Code/private_uploads/cvs/student01.pdf through student40.pdf
- Code/private_uploads/ssm/ssm_databridge_sample.pdf
- Code/private_uploads/ssm/ssm_technova_sample.pdf
- .gcloudignore configured to include Code/private_uploads in a LOCAL gcloud source upload.

All 42 documents are fictional workshop/demo documents. They are not real CVs,
personal records, or company registration certificates.

Install:
1. Extract this ZIP at the root of your local workshop2 repository (the folder
   containing Dockerfile). Merge/overwrite only the included .gcloudignore if
   you do not already have a custom one you need to preserve.
2. Confirm that Code/private_uploads/cvs/student01.pdf exists.
3. Build/deploy from the LOCAL repository, not a GitHub-connected trigger:
      gcloud run deploy limatch-auto-deploy --source . --region asia-southeast1
   Keep the existing Cloud Run service name, region, environment variables,
   secrets, and authentication settings if yours differ.
4. Do not git-add or commit Code/private_uploads. Code/.gitignore intentionally
   keeps these documents out of GitHub. The .gcloudignore exception is only for
   the local Cloud Build source upload.
5. The Dockerfile copies Code/ into /app/Code/, and Code/uploads.py resolves
   private_uploads/... relative to that directory. The documents are therefore
   inside the container image but remain accessible only through the app's
   authenticated CV/SSM routes.

Note:
A GitHub-connected Cloud Build trigger cannot see local files that are not in
the repository. Use a local source upload for this demo bundle, or configure
a private object-storage backend before returning to GitHub-triggered builds.
