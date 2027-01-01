"""Windows 11 desktop UserConsentVerifier. No biometric data or PIN enters the app."""
import ctypes as c
import os
import sys
import time
from contextlib import contextmanager
from uuid import UUID, uuid5

CLASS='Windows.Security.Credentials.UI.UserConsentVerifier'
STATICS='af4f3f91-564c-4ddc-b8b5-973447627c65'
INTEROP='39e050c3-4e74-441a-8dc0-b81104df949c'
ASYNC_INFO='00000036-0000-0000-c000-000000000046'
P=c.c_void_p
I=c.c_int32
OUT=c.POINTER(P)
# Typed WinRT IAsyncOperation<T> interface ID, using the Windows metadata signature.
def operation_id(enum):
    signature=('pinterface({9fc2b0bb-e446-44e2-aa61-9cab8f636af2};'
               'enum(Windows.Security.Credentials.UI.'+enum+';i4))')
    return str(uuid5(UUID('11f47ad5-7b73-42c0-abae-878b1e16adee'),signature))

def guid(value):
    return (c.c_ubyte*16).from_buffer_copy(UUID(value).bytes_le)

def checked(hr):
    if hr<0:
        raise OSError('Windows verification unavailable')

def method(obj,slot,*types):
    table=c.cast(obj,c.POINTER(c.POINTER(P))).contents
    return c.WINFUNCTYPE(I,P,*types)(table[slot])

@contextmanager
def interface():
    obj=P()
    try:
        yield obj
    finally:
        if obj.value:
            method(obj,2)(obj)  # IUnknown.Release

@contextmanager
def hstring(api,text):
    handle=P()
    checked(api.WindowsCreateString(text,len(text.encode('utf-16-le'))//2,c.byref(handle)))
    try:
        yield handle
    finally:
        api.WindowsDeleteString(handle)

def wait_result(operation,timeout):
    # IAsyncInfo.Status and IAsyncOperation<T>.GetResults. Run on an MTA worker.
    with interface() as info:
        checked(method(operation,0,P,OUT)(operation,guid(ASYNC_INFO),c.byref(info)))
        until=time.monotonic()+timeout
        while True:
            status=I(-1)
            checked(method(info,7,c.POINTER(I))(info,c.byref(status)))
            if status.value==1:
                result=I(-1)
                checked(method(operation,8,c.POINTER(I))(operation,c.byref(result)))
                return result.value
            if status.value!=0:
                raise OSError('Verification did not complete')
            if time.monotonic()>=until:
                method(info,9)(info)  # Cancel
                raise TimeoutError
            time.sleep(.06)

def invoke(hwnd=None,message=None):
    if sys.getwindowsversion().build<22000:
        raise OSError('Windows 11 required')
    api=c.WinDLL('combase')
    api.WindowsCreateString.argtypes=[c.c_wchar_p,c.c_uint32,OUT]
    api.WindowsDeleteString.argtypes=[P]
    api.RoGetActivationFactory.argtypes=[P,P,OUT]
    api.RoUninitialize.restype=None
    checked(api.RoInitialize(1))
    try:
        with hstring(api,CLASS) as name, interface() as factory, interface() as operation:
            checked(api.RoGetActivationFactory(name,guid(INTEROP if message else STATICS),c.byref(factory)))
            if not message:
                checked(method(factory,6,OUT)(factory,c.byref(operation)))
                # Check that the desktop-specific API is present too. No prompt.
                with interface() as desktop, interface() as typed:
                    checked(api.RoGetActivationFactory(name,guid(INTEROP),c.byref(desktop)))
                    iid=guid(operation_id('UserConsentVerifierAvailability'))
                    checked(method(operation,0,P,OUT)(operation,iid,c.byref(typed)))
                return wait_result(operation,8)
            user=c.WinDLL('user32')
            pid=c.c_ulong()
            if not hwnd or not user.GetWindowThreadProcessId(P(hwnd),c.byref(pid)) or pid.value!=os.getpid():
                raise OSError('Invalid owner window')
            with hstring(api,message) as prompt:
                iid=guid(operation_id('UserConsentVerificationResult'))
                checked(method(factory,6,P,P,P,OUT)(factory,P(hwnd),prompt,iid,c.byref(operation)))
                return wait_result(operation,90)
    finally:
        api.RoUninitialize()

STATUS={0:'available',1:'absent',2:'notConfigured',3:'disabled',4:'busy',5:'exhausted',6:'cancelled'}
def availability():
    try:
        return STATUS.get(invoke(),'unavailable')
    except (OSError,AttributeError,ValueError):
        return 'unavailable'

def verify(hwnd,message):
    if not hwnd or not isinstance(message,str) or not message.strip():
        return 'unavailable'
    try:
        result=invoke(hwnd,message)
        return 'verified' if result==0 else STATUS.get(result,'unavailable')
    except (OSError,AttributeError,ValueError):
        return 'unavailable'
