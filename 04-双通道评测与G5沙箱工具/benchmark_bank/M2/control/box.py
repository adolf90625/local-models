"""Synthetic experiments only. No account setup, no machine changes, no external service."""
import os,sys,hashlib,subprocess,shutil,ctypes as c,ctypes.wintypes as w,json,time,uuid,msvcrt,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import E,C,dump,sha,require
# J0 adapts H isolated_node.py. No broad write access.
kernel=c.WinDLL('kernel32',use_last_error=True)
userenv=c.WinDLL('userenv',use_last_error=True)
advapi=c.WinDLL('advapi32',use_last_error=True)
void=c.c_void_p
dword=w.DWORD
sz=c.c_size_t
ptr=c.byref
class Start(c.Structure):
    _fields_=[('cb',dword),('reserved',void),('desktop',void),('title',void)]+[(n,dword) for n in ('x','y','width','height','cols','rows','fill','flags')]+[('show',w.WORD),('cb2',w.WORD),('reserved2',void),('stdin',void),('stdout',void),('stderr',void),('attr',void)]
class Info(c.Structure):
    _fields_=[('process',void),('thread',void),('pid',dword),('tid',dword)]
class Caps(c.Structure):
    _fields_=[('sid',void),('capabilities',void),('count',dword),('reserved',dword)]
class Basic(c.Structure):
    _fields_=[('processTime',c.c_int64),('jobTime',c.c_int64),('flags',dword),('min',sz),('max',sz),('active',dword),('affinity',sz),('priority',dword),('sched',dword)]
class Extended(c.Structure):
    _fields_=[('basic',Basic),('io',c.c_uint64*6),('processmem',sz),('jobmem',sz),('peak',sz),('peakjob',sz)]
def check(v):
    if not v:raise c.WinError(c.get_last_error())
    return v
def container_sid(name):
    sid=void()
    key=c.c_wchar_p(name)
    hr=userenv.CreateAppContainerProfile(key,key,key,None,0,ptr(sid))
    if hr!=0:raise RuntimeError('create profile '+str(hr))
    with (C/'profiles.jsonl').open('a') as h:h.write(json.dumps(dict(created=name,ts=time.time()))+'\n')
    import atexit
    active=[True]
    def clean():
        if not active[0]:return
        for i in range(3):
            result=userenv.DeleteAppContainerProfile(key)
            if result==0:
                active[0]=False
                with (C/'profiles.jsonl').open('a') as h:h.write(json.dumps(dict(removed=name,ts=time.time()))+'\n')
                return
            time.sleep(.35)
        raise RuntimeError('test profile cleanup failed '+str(result))
    atexit.register(clean)
    s=c.c_wchar_p()
    check(advapi.ConvertSidToStringSidW(sid,ptr(s)))
    value=s.value
    kernel.LocalFree(c.cast(s,void))
    assert value.startswith('S-1-15-2-')
    return sid,value,clean
def grant(root,folder,sid,right):
    require(root.resolve().is_relative_to((E/'workdirs').resolve()),'box root')
    require(folder.resolve().is_relative_to(root.resolve()) and not folder.is_symlink() and not folder.is_junction() and folder!=root,'target')
    subprocess.run([os.environ['SystemRoot']+r'\System32\icacls.exe',str(folder),'/grant','*'+sid+':(OI)(CI)('+right+')'],capture_output=True,check=True,timeout=10)
class Box:
    def __init__(self,writable):
        self.id=uuid.uuid4().hex
        self.root=E/'workdirs'/('box-'+self.id)
        self.root.mkdir()
        self.jobroot=self.root/'repo'
        self.runner=self.root/'runner'
        self.sid,self.sidstr,self.clean=container_sid('QwenJ1R.'+self.id)
        require(not writable, "No writable repo for Node")
        self.writable=False
        for d in (self.jobroot,self.runner,self.root/'other') :d.mkdir()
        grant(self.root,self.runner,self.sidstr,'RX')
        grant(self.root,self.jobroot,self.sidstr,'RX')
        node=Path(shutil.which('node'))
        self.exe=self.runner/'node.exe'
        shutil.copyfile(node,self.exe)
        require(sha(self.exe)==sha(node),'node copy')
        self.node_hash=sha(self.exe)
    def run(self,args,timeout=5000):
        require(0<timeout<=30000,'timeout range')
        require(sha(self.exe)==self.node_hash,'node changed')
        st=Start();st.cb=c.sizeof(st);info=Info()
        length=sz()
        kernel.InitializeProcThreadAttributeList(None,2,0,ptr(length))
        attr=c.create_string_buffer(length.value)
        check(kernel.InitializeProcThreadAttributeList(attr,2,0,ptr(length)))
        st.attr=c.addressof(attr)
        caps=Caps(self.sid,None,0,0)
        check(kernel.UpdateProcThreadAttribute(attr,0,sz(0x20009),ptr(caps),sz(c.sizeof(caps)),None,None))
        kernel.CreateJobObjectW.restype=void
        job=void(check(kernel.CreateJobObjectW(None,None)))
        limits=Extended()
        limits.basic.flags=0x2000|0x8|0x100
        limits.basic.active=1
        limits.processmem=384*1024*1024
        check(kernel.SetInformationJobObject(job,9,ptr(limits),c.sizeof(limits)))
        rd,wr=os.pipe()
        ri,wi=os.pipe();os.close(wi)
        for fd in (ri,wr):os.set_inheritable(fd,True)
        handles=(void*2)(msvcrt.get_osfhandle(ri),msvcrt.get_osfhandle(wr))
        check(kernel.UpdateProcThreadAttribute(attr,0,sz(0x20002),handles,sz(c.sizeof(handles)),None,None))
        st.stdin=handles[0];st.stdout=st.stderr=handles[1];st.flags=0x100
        env={'SystemRoot':os.environ['SystemRoot'],'WINDIR':os.environ['WINDIR'],'TEMP':str(self.jobroot),'TMP':str(self.jobroot),'PATH':os.environ['SystemRoot']+r'\System32','NODE_DISABLE_COMPILE_CACHE':'1'}
        env.update(USERPROFILE=str(self.jobroot),LOCALAPPDATA=str(self.jobroot),APPDATA=str(self.jobroot),HOMEDRIVE=self.jobroot.drive,HOMEPATH=str(self.jobroot)[2:],SystemDrive=os.environ['SystemDrive'],ProgramData=os.environ['ProgramData'])
        block=c.create_unicode_buffer('\0'.join(k+'='+env[k] for k in sorted(env))+'\0')
        cmd=c.create_unicode_buffer(subprocess.list2cmdline([str(self.exe),*args]))
        deadline=False;created=False
        data=bytearray()
        def pump():
            with os.fdopen(rd,'rb',buffering=0) as stream:
                while piece:=stream.read(4096):
                    if len(data)<65536:data.extend(piece[:65536-len(data)])
        try:
            try:
                check(kernel.CreateProcessW(c.c_wchar_p(str(self.exe)),cmd,None,None,True,0x8000000|0x80000|0x400|4,block,c.c_wchar_p(str(self.jobroot)),ptr(st),ptr(info)))
                created=True
            finally:
                os.close(wr);os.close(ri)
            reader=threading.Thread(target=pump,daemon=True);reader.start()
            check(kernel.AssignProcessToJobObject(job,void(info.process)))
            token=void()
            check(advapi.OpenProcessToken(void(info.process),8,ptr(token)))
            try:
                flag=dword();length=dword()
                check(advapi.GetTokenInformation(token,29,ptr(flag),4,ptr(length)))
                if flag.value!=1:raise RuntimeError('not an AppContainer')
                # TokenCapabilities (30) is a TOKEN_GROUPS, starting with GroupCount.
                kernel.GetLastError()
                advapi.GetTokenInformation(token,30,None,0,ptr(length))
                capability_buf=c.create_string_buffer(max(16,length.value))
                check(advapi.GetTokenInformation(token,30,capability_buf,len(capability_buf),ptr(length)))
                require(dword.from_buffer(capability_buf).value==0,'unexpected capabilities')
            finally:kernel.CloseHandle(token)
            if kernel.ResumeThread(void(info.thread))==-1:raise c.WinError(c.get_last_error())
            wait=kernel.WaitForSingleObject(void(info.process),timeout)
            if wait==0x102:
                deadline=True
                check(kernel.TerminateJobObject(job,124))
                check(kernel.WaitForSingleObject(void(info.process),4000)==0)
            elif wait!=0:raise c.WinError(c.get_last_error())
            code=dword()
            check(kernel.GetExitCodeProcess(void(info.process),ptr(code)))
            reader.join(2)
            return dict(appcontainer=True,capabilities=0,timeout=deadline,exit=code.value,output=bytes(data).decode('utf8','replace'))
        finally:
            if created:
                if kernel.WaitForSingleObject(void(info.process),0)!=0:kernel.TerminateProcess(void(info.process),125)
                kernel.CloseHandle(void(info.process));kernel.CloseHandle(void(info.thread))
            else:os.close(rd)
            kernel.CloseHandle(job)
            kernel.DeleteProcThreadAttributeList(attr)
    def close(self):
        advapi.FreeSid(self.sid)
        self.clean()
        for attempt in range(51):
            try:
                if not self.exe.exists():return
                assert self.exe.resolve().parent==self.runner.resolve() and sha(self.exe)==self.node_hash
                self.exe.unlink()
                return
            except PermissionError:
                if attempt==50:raise
                time.sleep(.15)
