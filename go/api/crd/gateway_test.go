package crd

import (
	"context"
	"errors"
	"os"
	"strings"
	"testing"

	"github.com/stretchr/testify/assert"
	"go.uber.org/zap"
	"go.uber.org/zap/zaptest/observer"
	apiextv1 "k8s.io/apiextensions-apiserver/pkg/apis/apiextensions/v1"
	apiExtFake "k8s.io/apiextensions-apiserver/pkg/client/clientset/clientset/fake"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/runtime/schema"
	"k8s.io/client-go/dynamic/fake"
	"k8s.io/client-go/kubernetes/scheme"
	k8stesting "k8s.io/client-go/testing"
	ctrl "sigs.k8s.io/controller-runtime"
)

var (
	fakeProject = unstructured.Unstructured{
		Object: map[string]interface{}{
			"apiVersion": "test/v0",
			"kind":       "Project",
			"metadata": map[string]interface{}{
				"name":            "project-1",
				"namespace":       "project-1",
				"resourceVersion": "1234",
			},
		},
	}

	fakeClientWithResource = fake.NewSimpleDynamicClient(scheme.Scheme, &fakeProject)
	fakeClientNoResource   = fake.NewSimpleDynamicClientWithCustomListKinds(scheme.Scheme,
		map[schema.GroupVersionResource]string{
			{Group: "test", Version: "v0", Resource: "projects"}: "ProjectList",
		})
)

func TestDelete(t *testing.T) {
	t.Run("test delete CRD with no instance", func(t *testing.T) {
		// Prepare
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		apiExtClientStub := apiExtFake.NewSimpleClientset(crd)
		crdGateway := gateway{
			logger:        zap.NewExample(),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientNoResource,
		}

		// Action
		ctx := context.Background()
		err = crdGateway.Delete(ctx, crd)
		assert.NoError(t, err)
	})

	t.Run("test delete CRD with instance", func(t *testing.T) {
		// Prepare
		apiExtClientStub := apiExtFake.NewSimpleClientset()
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		crdGateway := gateway{
			logger:        zap.NewExample(),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientWithResource,
		}

		// Action
		ctx := context.Background()
		err = crdGateway.Delete(ctx, crd)
		assert.Error(t, err)
	})
}

func TestConditionalUpsert(t *testing.T) {
	t.Run("test upsert non existing CRD", func(t *testing.T) {
		// Prepare

		apiExtClientStub := apiExtFake.NewSimpleClientset()
		crdGateway := gateway{
			logger:        zap.NewExample(),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientNoResource,
		}

		// Action
		ctx := context.Background()
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		err = crdGateway.ConditionalUpsert(ctx, crd, false)
		assert.NoError(t, err)
	})

	t.Run("test upsert existing CRD with no change", func(t *testing.T) {
		// Prepare
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		apiExtClientStub := apiExtFake.NewSimpleClientset(crd)
		core, logs := observer.New(zap.ErrorLevel)
		crdGateway := gateway{
			logger:        zap.New(core),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientWithResource,
		}

		// Action
		ctx := context.Background()
		err = crdGateway.ConditionalUpsert(ctx, crd, false)
		assert.NoError(t, err)
		assert.Empty(t, logs.All(), "no incompatibility log when the schema is unchanged")
	})

	t.Run("test upsert existing CRD with compatible change", func(t *testing.T) {
		// Prepare
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		apiExtClientStub := apiExtFake.NewSimpleClientset(crd)
		crdGateway := gateway{
			logger:        zap.NewExample(),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientWithResource,
		}

		// Action
		ctx := context.Background()
		newCRD := crd.DeepCopy()
		// add a new property
		newCRD.Spec.Versions[0].Schema.OpenAPIV3Schema.Properties["newTestProperty"] = apiextv1.JSONSchemaProps{Type: "integer"}
		err = crdGateway.ConditionalUpsert(ctx, newCRD, false)
		assert.NoError(t, err)
	})

	t.Run("test upsert existing CRD with non compatible change but no instance", func(t *testing.T) {
		// Prepare
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		apiExtClientStub := apiExtFake.NewSimpleClientset(crd)
		crdGateway := gateway{
			logger:        zap.NewExample(),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientNoResource,
		}

		// Action
		ctx := context.Background()
		newCRD := crd.DeepCopy()
		// change property type
		testProperty := newCRD.Spec.Versions[0].Schema.OpenAPIV3Schema.Properties["spec"].Properties["meta"].Properties["testProperty"]
		testProperty.Type = "object"
		newCRD.Spec.Versions[0].Schema.OpenAPIV3Schema.Properties["spec"].Properties["meta"].Properties["testProperty"] = testProperty
		err = crdGateway.ConditionalUpsert(ctx, newCRD, false)
		assert.NoError(t, err)
	})

	t.Run("test upsert existing CRD with incompatible change enabled ", func(t *testing.T) {
		// Prepare
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		apiExtClientStub := apiExtFake.NewSimpleClientset(crd)
		crdGateway := gateway{
			logger:        zap.NewExample(),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientWithResource,
		}

		// Action
		ctx := context.Background()
		newCRD := crd.DeepCopy()
		// change property type
		testProperty := newCRD.Spec.Versions[0].Schema.OpenAPIV3Schema.Properties["spec"].Properties["meta"].Properties["testProperty"]
		testProperty.Type = "object"
		newCRD.Spec.Versions[0].Schema.OpenAPIV3Schema.Properties["spec"].Properties["meta"].Properties["testProperty"] = testProperty
		err = crdGateway.ConditionalUpsert(ctx, newCRD, true)
		assert.NoError(t, err)
	})

	t.Run("test upsert existing CRD with incompatible change", func(t *testing.T) {
		// Prepare
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		apiExtClientStub := apiExtFake.NewSimpleClientset(crd)
		crdGateway := gateway{
			logger:        zap.NewExample(),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientWithResource,
		}

		// Action
		ctx := context.Background()
		newCRD := crd.DeepCopy()
		// change property type
		testProperty := newCRD.Spec.Versions[0].Schema.OpenAPIV3Schema.Properties["spec"].Properties["meta"].Properties["testProperty"]
		testProperty.Type = "object"
		newCRD.Spec.Versions[0].Schema.OpenAPIV3Schema.Properties["spec"].Properties["meta"].Properties["testProperty"] = testProperty
		err = crdGateway.ConditionalUpsert(ctx, newCRD, false)
		assert.Error(t, err)
		assert.True(t, strings.Contains(err.Error(), "schema incompatible with existing instances"))
	})

	t.Run("test failed to create CRD", func(t *testing.T) {
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		apiExtClientStub := apiExtFake.NewSimpleClientset()
		apiExtClientStub.PrependReactor("create", "customresourcedefinitions",
			func(action k8stesting.Action) (handled bool, ret runtime.Object, err error) {
				return true, nil, errors.New("test error")
			})
		core, logs := observer.New(zap.ErrorLevel)
		crdGateway := gateway{
			logger:        zap.New(core),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientNoResource,
		}
		ctx := context.Background()
		err = crdGateway.ConditionalUpsert(ctx, crd, false)
		assert.Error(t, err, "failed to create CRD project.test: test error")
		if assert.Len(t, logs.All(), 1) {
			entry := logs.All()[0]
			assert.Equal(t, "failed to create CRD", entry.Message)
			assert.Equal(t, zap.ErrorLevel, entry.Level)
			assert.Equal(t, crd.Name, entry.ContextMap()["name"])
			assert.Equal(t, err.Error(), entry.ContextMap()["error"])
		}
	})

	t.Run("test failed to get existing CRD", func(t *testing.T) {
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		apiExtClientStub := apiExtFake.NewSimpleClientset()
		apiExtClientStub.PrependReactor("get", "customresourcedefinitions",
			func(action k8stesting.Action) (handled bool, ret runtime.Object, err error) {
				return true, nil, errors.New("test error")
			})
		core, logs := observer.New(zap.ErrorLevel)
		crdGateway := gateway{
			logger:        zap.New(core),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientNoResource,
		}
		ctx := context.Background()
		err = crdGateway.ConditionalUpsert(ctx, crd, false)
		assert.Error(t, err, "failed to get CRD project.test: test error")
		if assert.Len(t, logs.All(), 1) {
			entry := logs.All()[0]
			assert.Equal(t, "failed to get CRD", entry.Message)
			assert.Equal(t, zap.ErrorLevel, entry.Level)
			assert.Equal(t, crd.Name, entry.ContextMap()["name"])
			assert.Equal(t, err.Error(), entry.ContextMap()["error"])
		}
	})

	t.Run("test upsert CRD with missing version in new CRD", func(t *testing.T) {
		// Prepare existing CRD with multiple versions
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)

		// Create existing CRD with two versions
		existingCRD := crd.DeepCopy()
		existingCRD.Spec.Versions = append(existingCRD.Spec.Versions, apiextv1.CustomResourceDefinitionVersion{
			Name:    "v1",
			Served:  true,
			Storage: false,
			Schema:  existingCRD.Spec.Versions[0].Schema,
		})

		apiExtClientStub := apiExtFake.NewSimpleClientset(existingCRD)
		core, logs := observer.New(zap.ErrorLevel)
		crdGateway := gateway{
			logger:        zap.New(core),
			apiExtClient:  apiExtClientStub,
			dynamicClient: fakeClientNoResource,
		}

		// Action: Try to upsert with only one version (missing v1)
		ctx := context.Background()
		newCRD := crd.DeepCopy() // Only has v0, missing v1 that exists on server
		err = crdGateway.ConditionalUpsert(ctx, newCRD, false)

		// Assert: Should fail because v1 version exists on server but not in new CRD
		assert.Error(t, err)
		assert.Contains(t, err.Error(), "has version v1 that is not in the new CRD")
		if assert.Len(t, logs.All(), 1) {
			entry := logs.All()[0]
			assert.Equal(t, "CRD has version that is not in the new CRD", entry.Message)
			assert.Equal(t, zap.ErrorLevel, entry.Level)
			assert.Equal(t, crd.Name, entry.ContextMap()["name"])
			assert.Equal(t, "v1", entry.ContextMap()["version"])
			assert.Equal(t, err.Error(), entry.ContextMap()["error"])
		}
	})
}

func TestList(t *testing.T) {
	t.Run("test listing existing CRDs", func(t *testing.T) {
		crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
		assert.NotNil(t, crd)
		assert.NoError(t, err)
		apiExtClientStub := apiExtFake.NewSimpleClientset(crd)
		crdGateway := gateway{logger: zap.NewExample(), apiExtClient: apiExtClientStub}

		ctx := context.Background()
		crds, err := crdGateway.List(ctx)
		assert.NoError(t, err)
		assert.Equal(t, 1, len(crds.Items))
		assert.Equal(t, crd.Name, crds.Items[0].Name)
	})

	t.Run("test listing with error", func(t *testing.T) {
		apiExtClientStub := apiExtFake.NewSimpleClientset()
		apiExtClientStub.PrependReactor("list", "customresourcedefinitions",
			func(action k8stesting.Action) (handled bool, ret runtime.Object, err error) {
				return true, nil, errors.New("test error")
			})
		crdGateway := gateway{logger: zap.NewExample(), apiExtClient: apiExtClientStub}

		ctx := context.Background()
		_, err := crdGateway.List(ctx)
		assert.Error(t, err, "failed to list existing CRDs: test error")
	})
}

func TestHasInstances(t *testing.T) {
	crd, err := readCRDFromFile(testCRDManifestDir + "/project.pb.yaml")
	assert.NotNil(t, crd)
	assert.NoError(t, err)

	t.Run("test CRD with no instance", func(t *testing.T) {
		crdGateway := gateway{logger: zap.NewExample(), apiExtClient: nil, dynamicClient: fakeClientNoResource}

		has, e := crdGateway.hasInstances(context.Background(), crd)
		assert.False(t, has)
		assert.NoError(t, e)
	})

	t.Run("test CRD with instance", func(t *testing.T) {
		crdGateway := gateway{logger: zap.NewExample(), apiExtClient: nil, dynamicClient: fakeClientWithResource}

		has, e := crdGateway.hasInstances(context.Background(), crd)
		assert.True(t, has)
		assert.NoError(t, e)
	})

	t.Run("test list error", func(t *testing.T) {
		dynamicClientWithListError := fake.NewSimpleDynamicClient(scheme.Scheme)
		dynamicClientWithListError.PrependReactor("list", "projects",
			func(action k8stesting.Action) (handled bool, ret runtime.Object, err error) {
				return true, nil, errors.New("test error")
			})
		crdGateway := gateway{
			logger:        zap.NewExample(),
			apiExtClient:  nil,
			dynamicClient: dynamicClientWithListError,
		}

		_, e := crdGateway.hasInstances(context.Background(), crd)
		assert.Error(t, e, "failed to list existing instances of CRD projects.test: test error")
	})
}

func TestNewCRDGateway(t *testing.T) {
	os.Setenv("KUBECONFIG", "test_manifest/k8s.config")
	k8sConfig, err := ctrl.GetConfig()
	assert.NoError(t, err)
	crdGateway := NewCRDGateway(GatewayParams{
		Logger:    zap.Must(zap.NewDevelopment()),
		Scheme:    scheme.Scheme,
		K8sConfig: k8sConfig,
	})
	assert.NotNil(t, crdGateway)
}

func TestConditionalUpsert_removedFieldWithInstances(t *testing.T) {
	tests := []struct {
		name          string
		serverCRD     *apiextv1.CustomResourceDefinition
		newCRD        *apiextv1.CustomResourceDefinition
		dynamicClient func() *fake.FakeDynamicClient
		wantErrPath   string
		wantLogCount  int
		wantReasons   []interface{}
		wantOldHas    string
		wantNewLacks  string
	}{
		{
			name: "top-level spec field removed",
			serverCRD: &apiextv1.CustomResourceDefinition{
				ObjectMeta: metav1.ObjectMeta{Name: "widgets.example.com"},
				Spec: apiextv1.CustomResourceDefinitionSpec{
					Group: "example.com",
					Names: apiextv1.CustomResourceDefinitionNames{Plural: "widgets", Kind: "Widget", ListKind: "WidgetList"},
					Versions: []apiextv1.CustomResourceDefinitionVersion{{
						Name: "v1", Served: true, Storage: true,
						Schema: &apiextv1.CustomResourceValidation{OpenAPIV3Schema: &apiextv1.JSONSchemaProps{
							Type: "object",
							Properties: map[string]apiextv1.JSONSchemaProps{
								"spec": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
									"name":   {Type: "string"},
									"parent": {Type: "string"},
								}},
							},
						}},
					}},
				},
			},
			newCRD: &apiextv1.CustomResourceDefinition{
				ObjectMeta: metav1.ObjectMeta{Name: "widgets.example.com"},
				Spec: apiextv1.CustomResourceDefinitionSpec{
					Group: "example.com",
					Names: apiextv1.CustomResourceDefinitionNames{Plural: "widgets", Kind: "Widget", ListKind: "WidgetList"},
					Versions: []apiextv1.CustomResourceDefinitionVersion{{
						Name: "v1", Served: true, Storage: true,
						Schema: &apiextv1.CustomResourceValidation{OpenAPIV3Schema: &apiextv1.JSONSchemaProps{
							Type: "object",
							Properties: map[string]apiextv1.JSONSchemaProps{
								"spec": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
									"name": {Type: "string"},
								}},
							},
						}},
					}},
				},
			},
			dynamicClient: func() *fake.FakeDynamicClient {
				return fake.NewSimpleDynamicClientWithCustomListKinds(scheme.Scheme,
					map[schema.GroupVersionResource]string{
						{Group: "example.com", Version: "v1", Resource: "widgets"}: "WidgetList",
					},
					&unstructured.Unstructured{Object: map[string]interface{}{
						"apiVersion": "example.com/v1",
						"kind":       "Widget",
						"metadata":   map[string]interface{}{"name": "w-1", "namespace": "ns"},
					}})
			},
			wantErrPath:  "deleted field .spec.parent",
			wantLogCount: 1,
			wantReasons:  []interface{}{"deleted field .spec.parent"},
			wantOldHas:   `"parent":{"type":"string"}`,
			wantNewLacks: `"parent"`,
		},
		{
			name: "nested field removed",
			serverCRD: &apiextv1.CustomResourceDefinition{
				ObjectMeta: metav1.ObjectMeta{Name: "gadgets.example.com"},
				Spec: apiextv1.CustomResourceDefinitionSpec{
					Group: "example.com",
					Names: apiextv1.CustomResourceDefinitionNames{Plural: "gadgets", Kind: "Gadget", ListKind: "GadgetList"},
					Versions: []apiextv1.CustomResourceDefinitionVersion{{
						Name: "v1", Served: true, Storage: true,
						Schema: &apiextv1.CustomResourceValidation{OpenAPIV3Schema: &apiextv1.JSONSchemaProps{
							Type: "object",
							Properties: map[string]apiextv1.JSONSchemaProps{
								"status": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
									"phase": {Type: "string"},
									"owner": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
										"id":    {Type: "string"},
										"group": {Type: "string"},
									}},
								}},
							},
						}},
					}},
				},
			},
			newCRD: &apiextv1.CustomResourceDefinition{
				ObjectMeta: metav1.ObjectMeta{Name: "gadgets.example.com"},
				Spec: apiextv1.CustomResourceDefinitionSpec{
					Group: "example.com",
					Names: apiextv1.CustomResourceDefinitionNames{Plural: "gadgets", Kind: "Gadget", ListKind: "GadgetList"},
					Versions: []apiextv1.CustomResourceDefinitionVersion{{
						Name: "v1", Served: true, Storage: true,
						Schema: &apiextv1.CustomResourceValidation{OpenAPIV3Schema: &apiextv1.JSONSchemaProps{
							Type: "object",
							Properties: map[string]apiextv1.JSONSchemaProps{
								"status": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
									"phase": {Type: "string"},
									"owner": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
										"id": {Type: "string"},
									}},
								}},
							},
						}},
					}},
				},
			},
			dynamicClient: func() *fake.FakeDynamicClient {
				return fake.NewSimpleDynamicClientWithCustomListKinds(scheme.Scheme,
					map[schema.GroupVersionResource]string{
						{Group: "example.com", Version: "v1", Resource: "gadgets"}: "GadgetList",
					},
					&unstructured.Unstructured{Object: map[string]interface{}{
						"apiVersion": "example.com/v1",
						"kind":       "Gadget",
						"metadata":   map[string]interface{}{"name": "g-1", "namespace": "ns"},
					}})
			},
			wantErrPath:  "deleted field .status.owner.group",
			wantLogCount: 1,
			wantReasons:  []interface{}{"deleted field .status.owner.group"},
			wantOldHas:   `"group":{"type":"string"}`,
			wantNewLacks: `"group"`,
		},
		{
			name: "anyOf element removed reports its original index",
			serverCRD: &apiextv1.CustomResourceDefinition{
				ObjectMeta: metav1.ObjectMeta{Name: "sprockets.example.com"},
				Spec: apiextv1.CustomResourceDefinitionSpec{
					Group: "example.com",
					Names: apiextv1.CustomResourceDefinitionNames{Plural: "sprockets", Kind: "Sprocket", ListKind: "SprocketList"},
					Versions: []apiextv1.CustomResourceDefinitionVersion{{
						Name: "v1", Served: true, Storage: true,
						Schema: &apiextv1.CustomResourceValidation{OpenAPIV3Schema: &apiextv1.JSONSchemaProps{
							Type: "object",
							Properties: map[string]apiextv1.JSONSchemaProps{
								"spec": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
									"value": {AnyOf: []apiextv1.JSONSchemaProps{
										{Type: "string"},
										{Type: "integer"},
									}},
								}},
							},
						}},
					}},
				},
			},
			newCRD: &apiextv1.CustomResourceDefinition{
				ObjectMeta: metav1.ObjectMeta{Name: "sprockets.example.com"},
				Spec: apiextv1.CustomResourceDefinitionSpec{
					Group: "example.com",
					Names: apiextv1.CustomResourceDefinitionNames{Plural: "sprockets", Kind: "Sprocket", ListKind: "SprocketList"},
					Versions: []apiextv1.CustomResourceDefinitionVersion{{
						Name: "v1", Served: true, Storage: true,
						Schema: &apiextv1.CustomResourceValidation{OpenAPIV3Schema: &apiextv1.JSONSchemaProps{
							Type: "object",
							Properties: map[string]apiextv1.JSONSchemaProps{
								"spec": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
									"value": {AnyOf: []apiextv1.JSONSchemaProps{
										{Type: "string"},
									}},
								}},
							},
						}},
					}},
				},
			},
			dynamicClient: func() *fake.FakeDynamicClient {
				return fake.NewSimpleDynamicClientWithCustomListKinds(scheme.Scheme,
					map[schema.GroupVersionResource]string{
						{Group: "example.com", Version: "v1", Resource: "sprockets"}: "SprocketList",
					},
					&unstructured.Unstructured{Object: map[string]interface{}{
						"apiVersion": "example.com/v1",
						"kind":       "Sprocket",
						"metadata":   map[string]interface{}{"name": "x-1", "namespace": "ns"},
					}})
			},
			wantErrPath:  "deleted element at .spec.value.anyOf[1]",
			wantLogCount: 1,
			wantReasons:  []interface{}{"deleted element at .spec.value.anyOf[1]"},
			wantOldHas:   `"anyOf":[{"type":"string"},{"type":"integer"}]`,
			wantNewLacks: `"integer"`,
		},
		{
			name: "anyOf element modified reports its index",
			serverCRD: &apiextv1.CustomResourceDefinition{
				ObjectMeta: metav1.ObjectMeta{Name: "cogs.example.com"},
				Spec: apiextv1.CustomResourceDefinitionSpec{
					Group: "example.com",
					Names: apiextv1.CustomResourceDefinitionNames{Plural: "cogs", Kind: "Cog", ListKind: "CogList"},
					Versions: []apiextv1.CustomResourceDefinitionVersion{{
						Name: "v1", Served: true, Storage: true,
						Schema: &apiextv1.CustomResourceValidation{OpenAPIV3Schema: &apiextv1.JSONSchemaProps{
							Type: "object",
							Properties: map[string]apiextv1.JSONSchemaProps{
								"spec": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
									"value": {AnyOf: []apiextv1.JSONSchemaProps{
										{Type: "string"},
										{Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
											"a": {Type: "string"},
											"b": {Type: "string"},
										}},
									}},
								}},
							},
						}},
					}},
				},
			},
			newCRD: &apiextv1.CustomResourceDefinition{
				ObjectMeta: metav1.ObjectMeta{Name: "cogs.example.com"},
				Spec: apiextv1.CustomResourceDefinitionSpec{
					Group: "example.com",
					Names: apiextv1.CustomResourceDefinitionNames{Plural: "cogs", Kind: "Cog", ListKind: "CogList"},
					Versions: []apiextv1.CustomResourceDefinitionVersion{{
						Name: "v1", Served: true, Storage: true,
						Schema: &apiextv1.CustomResourceValidation{OpenAPIV3Schema: &apiextv1.JSONSchemaProps{
							Type: "object",
							Properties: map[string]apiextv1.JSONSchemaProps{
								"spec": {Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
									"value": {AnyOf: []apiextv1.JSONSchemaProps{
										{Type: "string"},
										{Type: "object", Properties: map[string]apiextv1.JSONSchemaProps{
											"a": {Type: "string"},
										}},
									}},
								}},
							},
						}},
					}},
				},
			},
			dynamicClient: func() *fake.FakeDynamicClient {
				return fake.NewSimpleDynamicClientWithCustomListKinds(scheme.Scheme,
					map[schema.GroupVersionResource]string{
						{Group: "example.com", Version: "v1", Resource: "cogs"}: "CogList",
					},
					&unstructured.Unstructured{Object: map[string]interface{}{
						"apiVersion": "example.com/v1",
						"kind":       "Cog",
						"metadata":   map[string]interface{}{"name": "x-1", "namespace": "ns"},
					}})
			},
			wantErrPath:  "deleted field .spec.value.anyOf[1].b",
			wantLogCount: 1,
			wantReasons:  []interface{}{"deleted field .spec.value.anyOf[1].b"},
			wantOldHas:   `"b":{"type":"string"}`,
			wantNewLacks: `"b"`,
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			core, logs := observer.New(zap.ErrorLevel)
			crdGateway := gateway{
				logger:        zap.New(core),
				apiExtClient:  apiExtFake.NewSimpleClientset(tt.serverCRD),
				dynamicClient: tt.dynamicClient(),
			}

			err := crdGateway.ConditionalUpsert(context.Background(), tt.newCRD, false)

			assert.ErrorContains(t, err, tt.wantErrPath)
			entries := logs.All()
			assert.Len(t, entries, tt.wantLogCount)
			for _, entry := range entries {
				fields := entry.ContextMap()
				assert.Equal(t, "incompatible CRD schema diff", entry.Message)
				assert.Equal(t, zap.ErrorLevel, entry.Level)
				assert.Equal(t, tt.serverCRD.Name, fields["name"])
				assert.Equal(t, "v1", fields["version"])
				assert.Equal(t, tt.wantReasons, fields["reasons"])
				assert.Contains(t, fields["old_schema"], tt.wantOldHas)
				assert.NotContains(t, fields["new_schema"], tt.wantNewLacks)
			}
		})
	}
}
