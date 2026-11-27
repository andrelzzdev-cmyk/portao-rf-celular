"""Entrypoint for the Portão RF smartphone-shaped desktop application."""

from phone_ui import PhoneGateApp


def main() -> None:
    app = PhoneGateApp()
    app.run()


if __name__ == "__main__":
    main()
