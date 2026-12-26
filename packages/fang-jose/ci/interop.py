"""Independent stdlib fixture for the bounded HS256 JWT consumer; public test data only."""
import base64
import hashlib
import hmac
import subprocess
import sys


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def token(header, claims):
    signing_input = b64(header) + b"." + b64(claims)
    tag = hmac.new(bytes([0x5A]) * 32, signing_input, hashlib.sha256).digest()
    return (signing_input + b"." + b64(tag)).decode("ascii")


def main():
    claims = b'{"iss":"test-issuer","aud":"orders","sub":"alice","exp":200}'
    canonical = token(b'{"alg":"HS256","typ":"at+jwt"}', claims)
    alternate = token(b'{\r\n "typ": "at+jwt", "alg" : "HS256" }', claims)
    subprocess.run([sys.argv[1], alternate, canonical], check=True, timeout=60)


if __name__ == "__main__":
    main()
