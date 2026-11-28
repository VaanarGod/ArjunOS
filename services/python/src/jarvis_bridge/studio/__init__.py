# SPDX-License-Identifier: Apache-2.0
"""Agent studio: features borrowed from Hermes Agent (MIT) and Dodaios (Apache-2.0), adapted to ArjunOS.

Each module names the file it adapts in its header; see NOTICE. Everything here is local-first: nothing that talks to the
network is on until the user switches it on, every tool still goes through PolicyEngine, and outside text is fenced as
untrusted data.
"""
