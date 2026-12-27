import subprocess,pathlib,re
ROOT=pathlib.Path(r'C:\Users\Admin\OneDrive - MUST University\Desktop\testfiy')
GIT=r'C:\Program Files\Git\cmd\git.exe'
subprocess.run([GIT,'add','-A'],cwd=ROOT)
diff=subprocess.run([GIT,'diff','--cached'],cwd=ROOT,capture_output=True,text=True).stdout
pat=re.compile(r'(?i)(api[_-]?key|secret|password|token)\s*=\s*["\'][^"\']{12,}["\']')
cur='';out=[]
for line in diff.splitlines():
    if line.startswith('+++ b/'): cur=line[6:]
    if line.startswith('+') and pat.search(line):
        # classify only
        low=line.lower()
        kind='test-like' if any(x in cur.lower() or x in low for x in ['test','fixture','example','dummy','correct horse','password123','secret-test']) else 'review'
        out.append(cur+' :: '+kind+' :: len='+str(len(line)))
(ROOT/'git_secret_locate_out.txt').write_text('\n'.join(out),encoding='utf-8')
subprocess.run([GIT,'reset'],cwd=ROOT)
print('located',len(out))
