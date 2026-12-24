// 営業ポータル（模擬）の、社内向けの小さな Web アプリ。corp の払い出し（config/landing-zones/sales-portal.yaml）に置く。
//
// 基盤の一部ではない。利用者（チーム）が自分で持つコードに当たるもので、チームのアプリ（config/teams/sales-portal.yaml の web）
// が、GitHub Actions（.github/workflows/samples.yaml）から、利用者の権限でデプロイする。
//
// - Web: 仮想マシン 1 台。パブリック IP なし。払い出しのサブネット snet-app に置く。起動時に、小さな Web サーバーを動かす
//   （パッケージは入れない。corp のスポークは、インターネットへ自由には出られないため）
// - データ: ストレージアカウント。パブリックなアクセスなし、共有キーなし。払い出しのサブネット snet-data の
//   プライベート エンドポイントからだけ使う。名前解決のレコードは、基盤のポリシーが、ハブの Private DNS ゾーンに登録する
// - 仮想マシンのマネージド ID に、ストレージのデータを読み書きする権限を付ける
//
// 基盤のガードレール（Enforce-GR-Storage0、Enforce-GR-Compute0）が拒否しない設定にしてある。
// 外すと、デプロイの事前検証で RequestDisallowedByPolicy になる。

targetScope = 'resourceGroup'

@description('払い出しの名前。リソースの名前に使う。')
param name string = 'sales-portal'

param location string = resourceGroup().location

@description('仮想マシンを置くサブネット（払い出しの snet-app）の ID。')
param appSubnetId string

@description('プライベート エンドポイントを置くサブネット（払い出しの snet-data）の ID。')
param dataSubnetId string

@description('仮想マシンの管理者の SSH 公開鍵。秘密鍵は、デプロイのたびに作って捨てる（だれもサインインしない。確かめるのは実行コマンドで行う）。')
@secure()
param sshPublicKey string

// ホストでの暗号化に対応する、いちばん小さい x64 のサイズ（1 vCPU、2 GB）。
// B シリーズは安いが、新しいサブスクリプションではコアの上限が 0 のことがある（2026-12-20、実環境の sales-portal）。
param vmSize string = 'Standard_F1als_v7'

@description('仮想マシンの管理者の名前。だれもサインインしないので、何でもよい。')
param adminUsername string = 'azureuser'

var tags = {
  workload: name
  purpose: 'sample'
}

// 名前は、サブスクリプションとリソースグループから決まる（作り直しても同じ名前になる）。
var suffix = uniqueString(subscription().id, resourceGroup().id)

resource storage 'Microsoft.Storage/storageAccounts@2024-01-01' = {
  name: 'st${replace(name, '-', '')}${take(suffix, 6)}'
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS'
  }
  properties: {
    publicNetworkAccess: 'Disabled'
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    defaultToOAuthAuthentication: true
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowCrossTenantReplication: false
    allowedCopyScope: 'AAD'
    encryption: {
      keySource: 'Microsoft.Storage'
      requireInfrastructureEncryption: true
      services: {
        blob: {
          enabled: true
          keyType: 'Account'
        }
        file: {
          enabled: true
          keyType: 'Account'
        }
        queue: {
          enabled: true
          keyType: 'Account'
        }
        table: {
          enabled: true
          keyType: 'Account'
        }
      }
    }
    networkAcls: {
      defaultAction: 'Deny'
      bypass: 'None'
    }
  }
}

resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2024-01-01' = {
  parent: storage
  name: 'default'
  properties: {
    containerDeleteRetentionPolicy: {
      enabled: true
      days: 7
    }
    deleteRetentionPolicy: {
      enabled: true
      days: 7
    }
  }
}

resource data 'Microsoft.Storage/storageAccounts/blobServices/containers@2024-01-01' = {
  parent: blobs
  name: 'data'
}

// DNS のゾーングループは作らない。基盤のポリシー（Deploy-Private-DNS-Zones）が、ハブのゾーンに登録する。
resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: 'pe-${storage.name}-blob'
  location: location
  tags: tags
  properties: {
    subnet: {
      id: dataSubnetId
    }
    privateLinkServiceConnections: [
      {
        name: 'blob'
        properties: {
          privateLinkServiceId: storage.id
          groupIds: [
            'blob'
          ]
        }
      }
    ]
  }
}

resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: 'nic-${name}-web'
  location: location
  tags: tags
  properties: {
    ipConfigurations: [
      {
        name: 'primary'
        properties: {
          subnet: {
            id: appSubnetId
          }
          privateIPAllocationMethod: 'Dynamic'
        }
      }
    ]
  }
}

// 起動時に、Python の標準の Web サーバーで 1 ページだけ返す（OS に初めから入っているものだけを使う）。
var cloudInit = '''#cloud-config
write_files:
  - path: /srv/web/index.html
    content: |
      <!doctype html><title>営業ポータル（模擬）</title><p>sales-portal sample is running</p>
  - path: /etc/systemd/system/sample-web.service
    content: |
      [Unit]
      Description=sample web
      After=network-online.target
      [Service]
      ExecStart=/usr/bin/python3 -m http.server 8080 --directory /srv/web
      Restart=always
      [Install]
      WantedBy=multi-user.target
runcmd:
  - systemctl daemon-reload
  - systemctl enable --now sample-web.service
'''

resource vm 'Microsoft.Compute/virtualMachines@2024-07-01' = {
  name: 'vm-${name}-web'
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    hardwareProfile: {
      vmSize: vmSize
    }
    securityProfile: {
      // ホストでの暗号化。払い出しで、サブスクリプションに機能（Microsoft.Compute/EncryptionAtHost）が登録してある。
      encryptionAtHost: true
      securityType: 'TrustedLaunch'
      uefiSettings: {
        secureBootEnabled: true
        vTpmEnabled: true
      }
    }
    storageProfile: {
      imageReference: {
        publisher: 'Canonical'
        offer: 'ubuntu-24_04-lts'
        sku: 'server'
        version: 'latest'
      }
      osDisk: {
        createOption: 'FromImage'
        deleteOption: 'Delete'
        managedDisk: {
          storageAccountType: 'Standard_LRS'
        }
      }
    }
    osProfile: {
      computerName: 'web'
      adminUsername: adminUsername
      customData: base64(cloudInit)
      linuxConfiguration: {
        disablePasswordAuthentication: true
        ssh: {
          publicKeys: [
            {
              path: '/home/${adminUsername}/.ssh/authorized_keys'
              keyData: sshPublicKey
            }
          ]
        }
      }
    }
    networkProfile: {
      networkInterfaces: [
        {
          id: nic.id
          properties: {
            deleteOption: 'Delete'
          }
        }
      ]
    }
    diagnosticsProfile: {
      bootDiagnostics: {
        enabled: true
      }
    }
  }
}

// ストレージ BLOB データ共同作成者。
var blobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'

resource vmCanUseData 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, vm.id, blobDataContributor)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataContributor)
    principalId: vm.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

output vmName string = vm.name
output storageName string = storage.name
