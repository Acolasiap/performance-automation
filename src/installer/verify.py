import zipfile
z = zipfile.ZipFile(r'D:/2026-12-04-23-31-49/installer_build/zhima_payload.zip')
a = z.read('resources/app.asar')
checks = {
    'AR_showClaimAutoLeak': b'AR_showClaimAutoLeak',
    'claim-auto/leak': b'claim-auto/leak',
    'mode register': b'mode:"register"',
    'update disabled': b'__update_disabled__',
}
for k, v in checks.items():
    print(k, ':', v in a)
print('readonly left:', b'mode:"readonly"' in a)
