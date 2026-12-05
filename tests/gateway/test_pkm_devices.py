import json
import hashlib
import uuid
import unittest

from local_llm_deploy.gateway.device_install import install, prepare
from local_llm_deploy.gateway.js_video_devices import manifest_hash
from local_llm_deploy.gateway.pkm_devices import PkmStore
from tests.gateway import test_native_device_gateways as support


class PkmDeviceGatewayTests(unittest.TestCase):
    setUp = support.NativeDeviceGatewayTests.setUp
    tearDown = support.NativeDeviceGatewayTests.tearDown
    request = support.NativeDeviceGatewayTests.request
    raw = support.NativeDeviceGatewayTests.raw
    pair = support.NativeDeviceGatewayTests.pair

    def test_native_install_pair_share_proxy_and_revoke(self):
        repo = self.root / 'pkm'
        asset = repo / 'working/lib/distributed/network/web/index.html'
        asset.parent.mkdir(parents=True)
        asset.write_text('<!doctype html><title>PKM</title>')
        result = install(prepare(self.root, pkm_repo=repo))
        self.assertEqual(result['secondaryListeners'], 0)
        self.assertEqual(result['apps'][0]['protocol'], 'x-pkm')
        again = install(prepare(self.root, pkm_repo=repo))
        self.assertTrue(again['imports'][0]['reused'])
        self.context.reload_apps()
        self.assertEqual(self.raw('/x-pkm/')[0], 200)
        self.assertEqual(self.raw('/x-pkm/api/library')[0], 401)
        workspace = 'w-' + str(uuid.uuid4())
        registration = {'workspaceId': workspace, 'name': 'Research Mac', 'workbenchUrl': self.url,
                        'code': self.pair('/x-pkm')}
        status, _, body = self.raw('/x-pkm/api/gateway/register', 'POST', body=registration)
        self.assertEqual(status, 201, body)
        token = json.loads(body)['token']
        content = 'c-' + str(uuid.uuid4())
        delivery = {'deliveryId': 'delivery-' + str(uuid.uuid4()), 'projectId': content, 'contentId': content,
                    'contentType': 'x-article', 'versionLabel': 'v1', 'ownerWorkspaceId': workspace,
                    'originWorkspaceId': workspace, 'revisionId': 'r-' + str(uuid.uuid4()),
                    'revisionNumber': 1, 'recordSequence': 1, 'id': 'XA-DEVICE-001', 'title': 'Article',
                    'status': 'ready', 'files': [{'name':'f0000-a.md','role':'f0000','bytes':0,
                    'sha256':hashlib.sha256(b'').hexdigest(),'relativePath':'nested/a.md'}], 'readOnly': False, 'availability': 'missing'}
        delivery['manifestHash'] = manifest_hash(delivery, PkmStore.metadata_fields, PkmStore.file_metadata_fields)
        heartbeat = {'workspaceId':workspace, 'sequence':1, 'shareProjects':True,
                     'projects':[{'projectId':content,'title':'Article'}], 'deliveries':[delivery]}
        status, _, body = self.raw('/x-pkm/api/gateway/heartbeat', 'POST',
                                   {'Authorization':'Bearer '+token}, heartbeat)
        self.assertEqual(status, 200, body)
        status, payload = self.request('/x-pkm/api/library')
        self.assertEqual(status, 200, payload)
        library = json.loads(payload)
        self.assertEqual(library['deliveries'][0]['contentType'], 'x-article')
        self.assertEqual(library['deliveries'][0]['files'][0]['relativePath'], 'nested/a.md')
        self.assertNotIn(token, payload.decode() if isinstance(payload,bytes) else payload)
        delivery['recordSequence'] = 2
        delivery['status'] = 'published'
        delivery['publications'] = [{'platform':'x','url':'https://x.example/post/1','revisionId':delivery['revisionId'],'reference':'research/evidence.md','referenceHash':'a'*64}]
        delivery['currentRevisionPublications'] = delivery['publications']
        heartbeat['sequence'] = 2
        self.assertEqual(self.raw('/x-pkm/api/gateway/heartbeat','POST',{'Authorization':'Bearer '+token},heartbeat)[0],200)
        delivery['contentType'] = 'youtube-short'
        heartbeat['sequence'] = 3
        self.assertEqual(self.raw('/x-pkm/api/gateway/heartbeat','POST',{'Authorization':'Bearer '+token},heartbeat)[0],409)
        status, payload = self.request('/x-pkm/api/gateway/proxies/'+workspace,
                                       {'url':self.url,'token':'private-workbench'},method='PUT')
        self.assertEqual(status,200,payload)
        status, payload = self.request('/x-pkm/devices/'+workspace+'/api/library')
        self.assertEqual(status,200,payload)
        self.assertEqual(self.raw('/x-pkm/devices/'+workspace+'/anything')[0],401)
        self.assertEqual(self.raw('/x-pkm/api/gateway/leave','POST',{'Authorization':'Bearer '+token}, {'workspaceId':workspace})[0],200)
        self.assertEqual(self.request('/x-pkm/devices/'+workspace+'/api/library')[0],404)


if __name__ == '__main__':
    unittest.main()
