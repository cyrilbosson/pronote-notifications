from colorama import Fore, Style
import hashlib
import json
import logging
import os
import secrets
from datetime import date, timedelta
from dotenv import load_dotenv
from getpass import getpass
from mailjet_rest import Client
from pathlib import Path
from typing import Optional

from pronotepy import ParentClient, dataClasses
from pronotepy.exceptions import ChildNotFound, ExpiredObject, PronoteAPIError

load_dotenv()

log = logging.getLogger(__name__)

TOKEN_KEYS = ("pronote_url", "username", "password", "uuid")
QR_KEYS = ("login", "jeton", "url")
# Horizon de surveillance (aujourd'hui inclus)
WATCH_DAYS = 14
RECEIVER_EMAILS = os.environ['RECEIVER_EMAILS'].split(',')

MAILJET_API_KEY = os.environ['MAILJET_API_KEY']
MAILJET_API_SECRET = os.environ['MAILJET_API_SECRET']

BASE_DIR = Path(__file__).resolve().parent
CREDENTIALS_PATH = BASE_DIR / "credentials.json"
STATE_PATH = BASE_DIR / "lessons_canceled.json"

mailjet = Client(auth=(MAILJET_API_KEY, MAILJET_API_SECRET), version='v3.1')

def load_canceled_state(path: Path = STATE_PATH) -> dict[str, bool]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    return {str(k): bool(v) for k, v in raw.items()}


def save_canceled_state(state: dict[str, bool], path: Path = STATE_PATH) -> None:
    path.write_text(json.dumps(state, indent=2, sort_keys=True))


def lesson_key(child: dataClasses.ClientInfo, lesson: dataClasses.Lesson) -> str:
    lesson_id = hashlib.sha256(b''.join([
        lesson.start.strftime("%Y-%m-%d %H:%M").encode(),
        lesson.subject.name.encode(),
        child.name.encode(),
    ])).hexdigest()
    return f"{lesson_id}"


def check_canceled_changes(
    child: dataClasses.ClientInfo,
    lessons: list,
    previous: dict[str, bool],
    current: dict[str, bool],
) -> list[dict]:
    """Compare canceled flags, update *current*, return change dicts.

    Pronote peut renvoyer plusieurs cours pour le même créneau (annulé + actif).
    Un créneau n'est annulé que si *tous* ses cours le sont.
    """
    meta: dict[str, dict] = {}

    for lesson in lessons:
        key = lesson_key(child, lesson)
        canceled = bool(lesson.canceled)
        # AND : dès qu'un cours du créneau est actif, le créneau n'est plus annulé
        if key in current:
            current[key] = current[key] and canceled
        else:
            current[key] = canceled

        # Préférer les métadonnées d'un cours non annulé pour l'affichage
        if key not in meta or not canceled:
            meta[key] = {
                "child": child.name,
                "when": lesson.start.strftime("%Y-%m-%d %H:%M"),
                "subject": lesson.subject.name if lesson.subject else "?",
                "key": key,
            }

    changes: list[dict] = []
    for key, info in meta.items():
        if key not in previous:
            # Nouveau cours déjà annulé → notifier aussi
            if current[key]:
                changes.append({**info, "canceled": True})
            continue
        if previous[key] == current[key]:
            continue
        changes.append({**info, "canceled": current[key]})
    return changes


class SafeParentClient(ParentClient):
    """ParentClient with refresh recursion guard and child re-selection."""

    def _reselect_child(self) -> None:
        previous_id = getattr(self, "_selected_child", None)
        previous_id = previous_id.id if previous_id is not None else None

        self.children = []
        for c in self.parametres_utilisateur["dataSec"]["data"]["ressource"][
            "listeRessources"
        ]:
            self.children.append(dataClasses.ClientInfo(self, c))

        if not self.children:
            raise ChildNotFound("No children were found.")

        selected = None
        if previous_id is not None:
            for child in self.children:
                if child.id == previous_id:
                    selected = child
                    break

        self._selected_child = selected or self.children[0]
        self.parametres_utilisateur["dataSec"]["data"][
            "ressource"
        ] = self._selected_child.raw_resource

    def post(
        self,
        function_name: str,
        onglet: Optional[int] = None,
        data: Optional[dict] = None,
    ) -> dict:
        post_data = {}
        if onglet:
            post_data["Signature"] = {
                "onglet": onglet,
                "membre": {"N": self._selected_child.id, "G": 4},
            }

        if data:
            post_data["data"] = data

        try:
            return self.communication.post(function_name, post_data)
        except PronoteAPIError as e:
            if isinstance(e, ExpiredObject):
                raise e

            log.info(
                "Have you tried turning it off and on again? ERROR: %s | %s",
                e.pronote_error_code,
                e.pronote_error_msg,
            )

            if self._refreshing:
                raise e

            self._refreshing = True
            try:
                self.refresh()
                self._reselect_child()
            finally:
                self._refreshing = False

            return self.communication.post(function_name, post_data)


def is_qr_payload(creds: dict) -> bool:
    return all(k in creds for k in QR_KEYS)


def is_token_payload(creds: dict) -> bool:
    return all(k in creds for k in TOKEN_KEYS)


def login(creds: dict) -> SafeParentClient:
    if is_token_payload(creds):
        return SafeParentClient.token_login(
            pronote_url=creds["pronote_url"],
            username=creds["username"],
            password=creds["password"],
            uuid=creds["uuid"],
            client_identifier=creds.get("client_identifier"),
            device_name=creds.get("device_name"),
            account_pin=creds.get("account_pin"),
        )

    if is_qr_payload(creds):
        pin = creds.get("pin") or getpass("PIN du QR code (4 chiffres): ")
        uuid = creds.get("uuid") or secrets.token_hex(8)
        # qrcode_login ignores avecPageConnexion; only login/jeton/url matter
        return SafeParentClient.qrcode_login(
            {
                "login": creds["login"],
                "jeton": creds["jeton"],
                "url": creds["url"],
            },
            pin=pin,
            uuid=uuid,
        )

    raise SystemExit(
        "credentials.json invalide: attendu format token "
        f"{TOKEN_KEYS} ou QR {QR_KEYS}"
    )

def send_email(messages: list[dict]) -> None:
    text_message = ""
    html_message = ""
    json_receivers = []

    for receiver in RECEIVER_EMAILS:
        json_receivers.append({
            "Email": receiver,
        })

    for line in messages:
        if line['canceled']:
            label = f"ANNULÉ"
            html_label = f"<span style=\"color: red;\">{label}</span>"
        else:
            label = f"RÉTABLI"
            html_label = f"<span style=\"color: green;\">{label}</span>"

        text_message += f"{label} {line['child']} — {line['when']} {line['subject']}\n"
        html_message += f"<p>{html_label} {line['child']} — {line['when']} <strong>{line['subject']}</strong></p>"

    data = {
        'Messages': [
            {
                'From': {
                    "Email": "contact@cyrilbosson.com",
                    "Name": "Cyril Bosson"
                },
                "Subject": "Certains cours ont été modifiés !",
                "TextPart": text_message,
                "HTMLPart": html_message,
                'To': json_receivers
            }
        ]
    }
    result = mailjet.send.create(data=data)

def main() -> None:
    path = CREDENTIALS_PATH
    creds = json.loads(CREDENTIALS_PATH.read_text())

    previous = load_canceled_state()
    current: dict[str, bool] = {}
    all_changes: list[str] = []

    day_from = date.today()
    day_to = day_from + timedelta(days=WATCH_DAYS - 1)

    client = None
    try:
        client = login(creds)
        if not client.logged_in:
            raise SystemExit("Login failed")

        for child in client.children:
            # print(Fore.GREEN + child.name + Style.RESET_ALL, child.id)
            client.set_child(child)

            lessons = client.lessons(day_from, day_to)
            all_changes.extend(
                check_canceled_changes(child, lessons, previous, current)
            )

            for lesson in lessons:
                subject = lesson.subject.name if lesson.subject else "?"
                flag = (
                    f"{Fore.RED}canceled{Style.RESET_ALL}"
                    if lesson.canceled
                    else "ok"
                )
                # print(lesson.id, lesson.start, Fore.YELLOW + subject + Style.RESET_ALL, flag)

        if previous and all_changes:
            print()
            print(Fore.CYAN + "Changements canceled :" + Style.RESET_ALL)
            for line in all_changes:
                if line['canceled']:
                    label = f"{Fore.RED}ANNULÉ{Style.RESET_ALL}"
                else:
                    label = f"{Fore.GREEN}RÉTABLI{Style.RESET_ALL}"
                print(f"{label} {line['child']} — {line['when']} {Fore.YELLOW}{line['subject']}{Style.RESET_ALL} ({line['key']})")

            send_email(all_changes)
        elif previous:
            print()
            print("Aucun changement.")
        else:
            print()
            print(f"État initial enregistré dans {STATE_PATH}")

        save_canceled_state(current)
    finally:
        if client is not None and client.logged_in:
            # IMPORTANT : le token change à chaque connexion / refresh
            CREDENTIALS_PATH.write_text(json.dumps(client.export_credentials(), indent=2))
            print(f"Credentials mises à jour dans {CREDENTIALS_PATH}")


if __name__ == "__main__":
    main()
