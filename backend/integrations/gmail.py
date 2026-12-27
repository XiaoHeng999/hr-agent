import base64
from functools import cached_property

import httplib2
from google.oauth2.credentials import Credentials
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import build


class Gmail:
    def __init__(self, config):
        self.config = config

    @cached_property
    def users(self):
        creds = Credentials.from_authorized_user_file(str(self.config.gmail_token_file))
        http = AuthorizedHttp(creds, http=httplib2.Http(timeout=20))
        return build("gmail", "v1", http=http, cache_discovery=False).users()

    @cached_property
    def mailbox(self):
        return self.users.getProfile(userId="me").execute()["emailAddress"].casefold()

    def list_messages(self):
        labels = self.users.labels().list(userId="me").execute()["labels"]
        label = next(
            (x["id"] for x in labels if x["name"] == self.config.gmail_label), None
        )
        if not label:
            raise RuntimeError("label_missing")
        ids = []
        token = None
        while True:
            page = (
                self.users.messages()
                .list(userId="me", labelIds=[label], pageToken=token)
                .execute()
            )
            ids.extend(x["id"] for x in page.get("messages", []))
            token = page.get("nextPageToken")
            if not token:
                return reversed(ids)

    def get_message(self, key):
        raw = (
            self.users.messages()
            .get(userId="me", id=key, format="raw")
            .execute()["raw"]
        )
        return base64.urlsafe_b64decode(raw + "===")
